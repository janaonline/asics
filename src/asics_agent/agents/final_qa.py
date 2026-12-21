"""Final QA: the checklist from the source prompt, run in code, for each step.

Step 1 (Sources): every link was found by a tool (or added by the team), was opened and
tested, and nothing unverified keeps a score.
Step 2 (Answers): every question has a status and useful notes, and every answer cites a
Citation Sheet row that exists, is marked for use, and is verified.
"""

import collections
import re
from pathlib import Path

from asics_agent import draft_mode, reason_codes
from asics_agent.links.accessibility import content_problem, is_india_code
from asics_agent.models import Answer, Issue, Source
from asics_agent.scoring.tolerance import SUM_TOLERANCE

GENERIC_NOTES = re.compile(r"^\s*(source checked|checked|n/?a|ok|done|verified)\.?\s*$", re.I)


def _flag(issues: list[Issue], severity: str, message: str, ref: str | None = None) -> None:
    issues.append(
        Issue(phase="final_qa", severity=severity, message=message, ref=ref, audience="team")
    )


_CRAWL_ORIGIN = re.compile(r"crawl: (?:menu|site)\b")


def _is_confirmed_home(s: Source, confirmed_homes: dict[str, str]) -> bool:
    """The row is the home page of an agency whose website is confirmed (a person, or the page itself
    proved it): the address came from the register or our own check and was opened by our own chain."""
    home = (confirmed_homes.get(s.parastatal_id) or "").strip().rstrip("/").lower()
    return bool(home) and s.url.strip().rstrip("/").lower() == home


def qa_sources(
    sources: list[Source], tool_urls: set[str], confirmed_homes: dict[str, str] | None = None
) -> list[Issue]:
    """`confirmed_homes`: {agency id: its confirmed website address}. For that exact address the two
    "not from a search" warnings are skipped: the website is confirmed, so there is nothing to confirm."""
    issues: list[Issue] = []
    confirmed_homes = confirmed_homes or {}
    for s in sources:
        ref = s.citation_id or f"{s.parastatal_id}: {s.url}"
        confirmed = _is_confirmed_home(s, confirmed_homes)
        if (
            s.provenance in {"web_search", "fetched_page"}
            and s.url not in tool_urls
            and not confirmed
            and not _CRAWL_ORIGIN.search(s.notes or "")  # a crawl row was read from a site page
        ):
            _flag(
                issues,
                "error",
                "This link was not found by a search in this run, so it may "
                "be made up. Remove it or check it by hand.",
                ref,
            )
        if s.provenance == "website_check" and s.url not in tool_urls and not confirmed:
            _flag(
                issues,
                "warning",
                "This website came from the register or our own check, not a search. Confirm it.",
                ref,
            )
        if not s.checked_at:
            _flag(issues, "error", "This link was never opened to check it. Check it by hand.", ref)
        if s.verification_status != "Verified" and (
            s.authority_score > 0 or s.accessibility == "Public"
        ):
            _flag(
                issues,
                "error",
                "This link could not be opened, but it still has a score or "
                "is marked Public. Correct it.",
                ref,
            )
        if is_india_code(s.url) and s.verification_status == "Verified":
            _flag(
                issues,
                "warning",
                "India Code link passed the automatic check. Open it once "
                "to confirm it shows the text of the Act.",
                ref,
            )
        if s.team_saved_copy and s.content_path and Path(s.content_path).exists():
            # The team's saved copy must pass the same content rules as a downloaded page.
            text = Path(s.content_path).read_text(encoding="utf-8")
            if content_problem(s.url, text)[0]:
                _flag(
                    issues,
                    "error",
                    "The saved copy of this page has too little readable text, or shows only "
                    "a summary, a login or an error page. Save the page again.",
                    ref,
                )
        if not s.notes.strip():
            _flag(issues, "error", "This source has no Notes. Add a short explanation.", ref)
    if not any(i.severity == "error" for i in issues):
        _flag(
            issues,
            "info",
            "Final checks passed: every link was found by a search or added "
            "by your team, and every link was opened and checked.",
        )
    return issues


CITATION_ID = re.compile(r"\b([A-Z][A-Z]*)-(\d+)\b")
_OTHER_IDS = re.compile(
    r"(?:ALSO:|Other sources used:)\s*(.+?)(?=\s*(?:CONFIRM:|SCORE-BLANK:|RTI-TARGET:|SCALE-MISMATCH|"
    r"Reviewer to capture)|$)",
    re.S,
)


def citations_used(a: Answer, prefixes=None) -> list[str]:
    """Every Citation ID an answer relies on: the main one and the ids its Notes name as other sources.

    A Citation ID is a prefix (an agency's short code, or ALL) and a number: BMTC-43. A financial year
    ("FY2024-25") or a question code ("SC-7") is not one. When `prefixes` is given (the prefixes of the
    Citation Sheet's own ids), only a token with one of those prefixes counts, so a real id that is not in
    the sheet (BMTC-999) is still found while "SC-7" is not."""
    ids = [a.citation_id] if a.citation_id else []
    for m in _OTHER_IDS.finditer(a.notes or ""):
        for prefix, number in CITATION_ID.findall(m.group(1)):
            if prefixes is None or prefix in prefixes:
                ids.append(f"{prefix}-{number}")
    return list(dict.fromkeys(ids))


def score_consistency(
    status: str, score, band: str, reason: str, max_score=None, confidence: str = ""
) -> list[str]:
    """What is inconsistent between a row's Status, band and score (S3-04); empty when it is consistent."""
    found = []
    if score is None:
        if status.startswith("Answered") and band and not reason:
            found.append(
                f'is Answered with the band "{band}" but has no score and no reason for it'
            )
    else:
        # a draft zero (draft mode) keeps the status Insufficient Evidence and carries a confidence level
        draft_zero = (
            status == "Insufficient Evidence"
            and float(score) == 0
            and confidence in (draft_mode.LEVELS)
        )
        if status in ("Insufficient Evidence", "Not Applicable") and not draft_zero:
            found.append(f"has the status {status} but a score of {float(score):g}")
        if float(score) < -SUM_TOLERANCE:
            found.append(f"has a negative score ({float(score):g})")
        if max_score is not None and float(score) > max_score + SUM_TOLERANCE:
            found.append(f"has a score ({float(score):g}) above the Max Score ({max_score:g})")
    return found


def qa_answers(
    answers: list[Answer],
    citations: list[Source],
    applicability: dict[str, list[str]],
    questions: dict | None = None,
) -> list[Issue]:
    issues: list[Issue] = []
    every = {s.citation_id for s in citations}
    prefixes = {cid.rsplit("-", 1)[0] for cid in every if "-" in cid} | {"ALL"}
    reasons: collections.Counter = collections.Counter()
    usable = {
        s.citation_id: s
        for s in citations
        if s.use_for_answers and s.verification_status == "Verified"
    }
    answered = {(a.parastatal_id, a.question_id): a for a in answers}
    for parastatal_id, question_ids in applicability.items():
        for qid in question_ids:
            ref = f"{parastatal_id}/{qid}"
            a = answered.get((parastatal_id, qid))
            if a is None:
                _flag(issues, "error", "This question has no answer row.", ref)
                continue
            if not a.status:
                _flag(issues, "error", "This question has no Status.", ref)
            q = (questions or {}).get(qid)
            for problem in score_consistency(
                a.status,
                a.proposed_score,
                a.rubric_band,
                a.blank_reason,
                getattr(q, "max_score", None),
                a.confidence,
            ):
                _flag(issues, "error", f"This row {problem}.", ref)
            for cid in citations_used(a, prefixes):
                if cid not in every:
                    _flag(
                        issues,
                        "error",
                        f"The answer uses {cid}, which is not in the Citation Sheet.",
                        ref,
                    )
            if a.proposed_score is None and a.status != "Not Applicable":
                if a.blank_reason:
                    reasons[a.blank_reason] += 1
                else:
                    reasons[reason_codes.FINAL_CHECK] += 1
                    _flag(
                        issues,
                        "warning",
                        f"Final check: the score is blank and no reason is recorded ({a.status}). "
                        "A person should look at it.",
                        ref,
                    )
            if len(a.notes.strip()) < 30 or GENERIC_NOTES.match(a.notes):
                _flag(issues, "error", "This question's Notes are missing or too vague.", ref)
            if a.source_used == "Sub-indicators":
                continue
            if a.citation_id and a.citation_id not in usable:
                _flag(
                    issues,
                    "error",
                    f"The answer cites {a.citation_id}, which is not a "
                    "verified Citation Sheet row marked for use.",
                    ref,
                )
            elif a.citation_id and a.citation_url != usable[a.citation_id].url:
                _flag(
                    issues,
                    "error",
                    f"The answer's link doesn't match {a.citation_id}'s link "
                    "in the Citation Sheet.",
                    ref,
                )
            if a.status.startswith("Answered") and not a.citation_id:
                _flag(issues, "error", "Marked as answered but doesn't name its Citation ID.", ref)
    for line in reason_codes.reason_summary(reasons):
        _flag(issues, "info", line)
    if not any(i.severity == "error" for i in issues):
        _flag(
            issues,
            "info",
            "Final checks passed: every question has a status and notes, and "
            "every answer cites a checked Citation Sheet row.",
        )
    return issues
