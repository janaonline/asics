"""Sub-agent 3 — Links database (Citation Sheet), one run per parastatal.

1. Re-test every existing Citation Sheet row (from an earlier run or a previous-phase
   workbook). Previous verification is never trusted.
2. Research new official sources for the questions that apply to this parastatal.
3. Fill gaps: a second, targeted search for questions that still have no verified source.
4. Vet each URL: tool-returned verbatim -> human-accessibility test -> relevance and
   authority review -> score caps. The results feed the links database.
"""

import dataclasses
import re
from pathlib import Path
from urllib.parse import urlparse

from langgraph.graph import END, START, StateGraph

from asics_agent import cutoff, run_state, source_requirements
from asics_agent.agent_setup import MemoryScope
from asics_agent.agents.common import (
    HUMAN_DOUBT_NOTE,
    CandidateList,
    CandidateSource,
    memory_note,
    own_domains,
    question_digest,
    tool_note,
    vet_many,
)
from asics_agent.agents.state import ParastatalTask, ParastatalTaskOutput
from asics_agent.categories import agent_for
from asics_agent.crawl import decide, page_decisions
from asics_agent.crawl import pages as crawl_pages
from asics_agent.crawl import promote as site_promote
from asics_agent.crawl import run as site_crawl
from asics_agent.crawl.crawler import CrawlConfig
from asics_agent.crawl.seeds import Seed
from asics_agent.links import crawl, marks
from asics_agent.links.accessibility import site_of
from asics_agent.links.fetch_chain import NOT_RETRIED_NOTE, tried_in
from asics_agent.links.manual import team_check
from asics_agent.llm import CallFailed, call_json
from asics_agent.models import Issue, Source
from asics_agent.progress import report
from asics_agent.run_options import current_options
from asics_agent.services import Services
from asics_agent.tools import ToolContext


def _with_note(home: Source, note: str) -> Source:
    """The home page row with its SITE-CRAWL note replaced by `note`."""
    stale = re.sub(rf"{source_requirements.SITE_CRAWL}:[^\n]*?(?:\.(?=\s|$)|$)", "", home.notes)
    return home.model_copy(update={"notes": f"{stale.strip()} {note}".strip()})


def _home_row(rows: list[Source], own: str) -> Source | None:
    """The agency's home page row: verified, live (not archived), on its own site, saved as HTML."""
    return next(
        (
            s
            for s in rows
            if s.verification_status == "Verified"
            and not marks.cannot_support_zero(s.copy_type)
            and site_of(s.url) == own
            and s.snapshot_path
            and s.snapshot_path.endswith(".html")
            and Path(s.snapshot_path).exists()
            and (
                (s.source_type or "").strip().lower() == "official website"
                or urlparse(s.url).path in ("", "/")
            )
        ),
        None,
    )


def own_domain(website: str | None) -> set[str]:
    """The agency's own official domain, for the source finder's allowed domains. gov.in and
    nic.in sites are allowed already."""
    host = (urlparse(website or "").hostname or "").removeprefix("www.")
    if not host or host.endswith((".gov.in", ".nic.in")):
        return set()
    return {host}


def finder_domains(parastatal) -> set[str]:
    """The extra domain the source finder may search and open: the agency's own website, and only a
    CONFIRMED one. A proposed website, or a weak candidate, is never added (agents/website_rule.py)."""
    if getattr(parastatal, "website_status", "") == "proposed":
        return set()
    return own_domain(getattr(parastatal, "official_website", ""))


def use_after_retest(old, source) -> tuple[bool, str]:
    """(Use for Answers?, a note) for an earlier row after it was re-tested.

    A human-verified row always keeps the team's decision: a person who set it to No keeps No.
    The team's decision is kept, with one exception: a row that was "No" only because its link
    could not be opened (it was not verified, and the team did not add it) is switched to "Yes"
    when it now opens and passes the check. Without this a link recovered by a fix would stay
    unused. A row the team unticked while it was verified, or one the team added, stays as it was."""
    if old.human_verified:
        return old.use_for_answers, ""
    if (
        not old.use_for_answers
        and old.verification_status != "Verified"
        and old.found_by != "Your team"
        and source.verification_status == "Verified"
    ):
        return True, (
            "Now verified, so Use for Answers is set to Yes (it was No only because the link "
            "could not be opened before). "
        )
    return old.use_for_answers, ""


def _verified_questions(task: ParastatalTask) -> set[str]:
    sources = task.get("sources", []) + task.get("known_sources", [])
    return {q for s in sources if s.verification_status == "Verified" for q in s.question_ids}


def covered_questions(task: ParastatalTask, settings) -> set[str]:
    """The questions that already have what they need. Without the required_sources setting: any
    verified source tagged for the question. With it, a question that has a zero rule is covered
    only when every document it requires has a usable row (source_requirements.coverage); a
    question without one keeps the earlier rule."""
    old = _verified_questions(task)
    if not settings.required_sources:
        return old
    sources = task.get("sources", []) + task.get("known_sources", [])
    questions = task.get("task_questions", [])
    covered, _, _ = source_requirements.coverage(
        questions, task["parastatal"], sources, rule=cutoff.rule_from(settings)
    )
    return covered | {
        q.id for q in questions if not source_requirements.has_rule(q) and q.id in old
    }


def fetch_issues(parastatal, sources, settings=None) -> list[Issue]:
    """Needs Attention lines for how the staged fetch obtained the agency's copies (links/fetch_chain.py):
    archived copies, stale archives, copies read without a verified certificate, links not retried this
    run, and a browser that is not installed. Each line lists the Citation IDs."""
    archived, stale, cert, skipped = [], [], [], []
    partial, check_tx, claude_read, repaired, pending = [], [], [], [], []
    no_browser = False
    seen = set()
    for s in sources:
        if s.url in seen:
            continue
        seen.add(s.url)
        label = s.citation_id or s.title
        notes = s.notes or ""
        if marks.is_stale(s.copy_type):
            stale.append(f"{label} ({s.copy_type})")
        elif marks.is_archived(s.copy_type):
            archived.append(f"{label} ({s.copy_type})")
        if marks.has(s.copy_type, marks.CERT):
            cert.append(label)
        if marks.has(s.copy_type, marks.PARTIAL_SCAN):
            missing = re.search(r"Pages not read: ([\d, ]+)\.", notes)
            partial.append(
                f"{label}" + (f" (pages not read: {missing.group(1)})" if missing else "")
            )
        if marks.has(s.copy_type, marks.CHECK_TRANSCRIPTION):
            found = re.search(r"Transcription check: ([^\n]*?)\.(?= Copy type|$)", notes)
            check_tx.append(f"{label}" + (f" ({found.group(1)})" if found else ""))
        if marks.is_claude_read(s.copy_type):
            claude_read.append(label)
        if marks.has(s.copy_type, marks.REPAIRED):
            repaired.append(label)
        if marks.has(s.copy_type, marks.SCAN_PENDING):
            pending.append(label)
        if NOT_RETRIED_NOTE in notes:
            skipped.append(label)
        no_browser = no_browser or "browser not installed" in notes
    limit = getattr(settings, "archive_max_age_days", 365)
    name = parastatal.name

    def line(message: str) -> Issue:
        return Issue(
            phase="links",
            severity="warning",
            ref=parastatal.id,
            audience="team",
            message=f"{name}: {message}",
        )

    out = []
    if archived:
        out.append(
            line(
                f"{len(archived)} source(s) are ARCHIVED copies from the Wayback Machine, because the "
                f"live page did not open: {', '.join(archived)}. They are used for answers but can "
                "support a positive finding only: never a zero, a required source or a complete "
                "crawl. Open the live page; if it opens now, run Step 1 again to replace the copy."
            )
        )
    if stale:
        out.append(
            line(
                f"{len(stale)} link(s) have only a stale archived copy (older than {limit} days), "
                f"which is not used: {', '.join(stale)}. A person must open the live page."
            )
        )
    if partial:
        out.append(
            line(
                f"{len(partial)} scanned document(s) were only PARTLY read by Claude (some pages did not "
                f"come back): {'; '.join(partial)}. A partial scan can support a positive finding but "
                "never a zero, a required source or a complete crawl. Run Step 1 again to read the "
                "missing pages (only those are read again), or save a readable copy by hand."
            )
        )
    if check_tx:
        out.append(
            line(
                f"{len(check_tx)} scanned document(s) may have dropped text in the transcription "
                f'(marked "check transcription"): {"; ".join(check_tx)}. Compare them with the PDF '
                "before relying on them; they cannot support a zero."
            )
        )
    if claude_read:
        out.append(
            Issue(
                phase="links",
                severity="info",
                ref=parastatal.id,
                audience="team",
                message=f"{name}: {len(claude_read)} source(s) are text that Claude transcribed from "
                f'scanned pages ("read by Claude"), not text taken from the file: '
                f"{', '.join(claude_read)}. Spot-check a quoted passage against the PDF.",
            )
        )
    if repaired:
        out.append(
            Issue(
                phase="links",
                severity="info",
                ref=parastatal.id,
                audience="team",
                message=f"{name}: {len(repaired)} PDF(s) were damaged and rewritten by the app so their "
                f'text could be read ("repaired"): {", ".join(repaired)}.',
            )
        )
    if pending:
        out.append(
            line(
                f"scan reading is in progress for {len(pending)} document(s): {', '.join(pending)}. "
                "Run Step 1 or a re-check later to collect the result."
            )
        )
    if cert:
        out.append(
            line(
                f"{len(cert)} source(s) were read without verifying the website's security "
                f"certificate (allowed for the agency's own site and .gov.in / .nic.in only): "
                f"{', '.join(cert)}. Check that the page is the right one."
            )
        )
    if skipped:
        out.append(
            line(
                f"{len(skipped)} link(s) were not retried this run (a recent failure is remembered, "
                f"or the fetch chain's time cap was reached): {', '.join(skipped)}. Run Step 1 again "
                "later, or open them in a browser."
            )
        )
    if no_browser:
        out.append(
            line(
                "the browser stage could not run because Chromium is not installed on this "
                "computer, so JavaScript pages were not opened. Run `uv run playwright install "
                "chromium` once, then run Step 1 again."
            )
        )
    return out


def human_verified_issues(parastatal, sources) -> list[Issue]:
    """Needs Attention lines for the agency's human-verified rows: one line for those the assessor
    doubts and one for those the app could not open, each listing the Citation IDs. The rows keep
    their flag and the team's Use for Answers decision (the lines only ask for a look)."""
    doubted, unopened = [], []
    seen = set()
    for s in sources:
        if not s.human_verified or s.url in seen:
            continue
        seen.add(s.url)
        label = s.citation_id or s.title
        if HUMAN_DOUBT_NOTE in (s.notes or ""):
            doubted.append(label)
        elif s.verification_status != "Verified":
            unopened.append(label)
    out = []
    if doubted:
        out.append(
            Issue(
                phase="links",
                severity="warning",
                ref=parastatal.id,
                audience="team",
                message=f"{parastatal.name}: the assessor doubts {len(doubted)} human-verified "
                f"source(s): {', '.join(doubted)}. They stay marked Human-Verified? and in use "
                "(your decision), but please check that each supports what it is listed for.",
            )
        )
    if unopened:
        out.append(
            Issue(
                phase="links",
                severity="warning",
                ref=parastatal.id,
                audience="team",
                message=f"{parastatal.name}: {len(unopened)} human-verified source(s) could not "
                f"be opened by the app: {', '.join(unopened)}. Open each in a browser, save the "
                "page as PDF in evidence/manual/<Citation ID>.pdf, and run Step 1 or Step 2 again.",
            )
        )
    return out


def _missing_note(task: ParastatalTask, settings, missing_ids: list[str]) -> str:
    """What each uncovered question still lacks, for the second search."""
    if not settings.required_sources:
        return ""
    sources = task.get("sources", []) + task.get("known_sources", [])
    by_id = {q.id: q for q in task.get("task_questions", [])}
    lines = []
    for qid in missing_ids:
        q = by_id.get(qid)
        req = source_requirements.required_for(qid)
        if q is None or req is None or not req.has_zero_rule:
            continue
        gate = source_requirements.check(
            req, task["parastatal"], sources, rule=cutoff.rule_from(settings)
        )
        if gate.state in ("missing", "unreadable"):
            lacks = gate.missing_text() or "a required source that did not open"
            lines.append(f"- {qid} still lacks: {lacks}")
    return ("Still missing for these questions:\n" + "\n".join(lines) + "\n") if lines else ""


def build_links_agent(services: Services):
    def retest_existing(task: ParastatalTask) -> dict:
        p, earlier = task["parastatal"], task.get("existing", [])
        if not earlier:
            return {}
        report(p.id, f"Re-checking {len(earlier)} link(s) from the existing Citation Sheet")
        candidates = [
            CandidateSource(
                title=o.title,
                url=o.url,
                source_type=o.source_type,
                useful_for=o.useful_for,
                question_ids=o.question_ids,
                human_verified=o.human_verified,
            )
            for o in earlier
        ]
        sources, issues = [], []
        results = vet_many(
            services,
            task["run"],
            p,
            candidates,
            provenance="phase1_citation_sheet",
            allowed_urls=None,
            label="Re-checking earlier links",
            # A saved copy by the team is kept if the automatic check still fails.
            team_copies={o.url: copy for o in earlier if (copy := team_check(o))},
            own_hosts=own_domains(p, earlier),
        )
        for old, (_, source, vet_issues) in zip(earlier, results, strict=True):
            issues += vet_issues
            if source:
                use, why = use_after_retest(old, source)
                source = source.model_copy(
                    update={
                        "citation_id": old.citation_id,
                        "use_for_answers": use,
                        "team_notes": old.team_notes,
                        "found_by": old.found_by,
                        "provenance": old.provenance,
                        "human_verified": old.human_verified,
                    }
                )
                previous = f"Previous status: {old.verification_status or 'blank'}"
                if old.authority_score:
                    previous += f", score {old.authority_score:g}"
                source.notes = f"Re-tested this run. {previous}. {why}{source.notes}"
                sources.append(source)
        return {"sources": sources, "issues": issues}

    def research(task: ParastatalTask, questions, already: set[str], note: str) -> dict:
        p, run = task["parastatal"], task["run"]
        required = services.settings.required_sources
        known = set(task.get("known_urls", []))
        report(
            p.id,
            f"Searching the web for sources for {len(questions)} question(s) "
            "(this usually takes a few minutes)",
        )
        try:
            found, urls, rejected = call_json(
                services,
                agent_for(services.settings, "sources"),
                f"{services.settings.unit_label}: {p.name} ({p.id}), type {p.type}\n"
                f"City: {run.city_name}, {run.state_name}. City government (ULG): {run.ulg}\n"
                + (
                    f"Official website: {p.official_website} (only proposed, NOT confirmed: do "
                    "not use it as a source)\n"
                    if p.official_website and p.website_status == "proposed"
                    else f"Official website: {p.official_website or 'not confirmed'}\n"
                )
                + (source_requirements.legal_base_line(p) if required else "")
                + (
                    "Shared state laws already in the Citation Sheet for every parastatal "
                    "(do not search for these again):\n" + "\n".join(task["shared_laws"]) + "\n"
                    if task.get("shared_laws")
                    else ""
                )
                + "\n"
                f"{note}\nQuestions to support:\n"
                f"{question_digest(questions, requirements=required, parastatal=p)}\n\n"
                "Already in the Citation Sheet (skip these):\n"
                + ("\n".join(sorted(already)) or "(none)"),
                CandidateList,
                scope=(
                    scope := MemoryScope(
                        city=run.city_name,
                        parastatals=[p.id],
                        sections=sorted({q.pillar for q in questions}),
                    )
                ),
                known_urls=known,
                tool_context=(tools := ToolContext(services=services, run=run, progress_key=p.id)),
                web_max_uses=services.settings.find_sources_max_uses,
                web_domains=finder_domains(p),
                cache_dir=run_state.llm_dir(run),
            )
        except CallFailed as exc:
            report(p.id, f"Stopped this search: {exc}")
            return {
                "issues": [
                    Issue(
                        phase="links",
                        severity="warning",
                        ref=p.id,
                        audience="team",
                        message=f"{p.name}: a search for sources didn't finish ({exc}). Sources found "
                        "so far are kept; run Step 1 again to try once more.",
                    )
                ]
            }

        sources = []
        issues = [Issue(phase="links", severity="info", ref=p.id, message=m) for m in rejected]
        issues += memory_note(scope, p.id, "Citation builder")
        issues += tool_note(tools, p.id, "Citation builder")
        if found.notes:
            issues.append(Issue(phase="links", severity="info", ref=p.id, message=found.notes))
        # Sources already checked this run (the official website, re-tested earlier rows):
        # keep the question tags the search gives them, without checking them again.
        fresh = {x.url: x for x in task.get("known_sources", []) + task.get("sources", [])}
        to_check = []
        for candidate in found.sources:
            if candidate.url in fresh:
                known_source = fresh[candidate.url]
                sources.append(
                    known_source.model_copy(
                        update={
                            "question_ids": sorted(
                                set(known_source.question_ids) | set(candidate.question_ids)
                            )
                        }
                    )
                )
            elif candidate.url not in already:
                already.add(candidate.url)
                to_check.append(candidate)
        report(p.id, f"Found {len(to_check)} new possible source(s); opening and checking each")
        for _, source, vet_issues in vet_many(
            services,
            run,
            p,
            to_check,
            provenance="web_search",
            allowed_urls=urls | known,
            own_hosts=own_domains(p, [*task.get("known_sources", []), *task.get("sources", [])]),
        ):
            issues += vet_issues
            if source:
                sources.append(source)
        return {"sources": sources, "tool_urls": sorted(urls), "issues": issues}

    def discover_sources(task: ParastatalTask) -> dict:
        already = {s.url for s in task.get("existing", [])} | set(task.get("covered_urls", []))
        questions = task["task_questions"]
        if task.get("existing") and not current_options().full_refresh:
            # A repeat run: the re-tested Citation Sheet rows that are still verified keep
            # their questions; search only for the rest (fill_gaps then tries once more).
            covered = covered_questions(task, services.settings)
            questions = [q for q in questions if q.id not in covered]
            what = (
                "what they require" if services.settings.required_sources else "a verified source"
            )
            if not questions:
                report(task["parastatal"].id, f"Every question already has {what}")
                return {}
            report(
                task["parastatal"].id,
                f"{len(task['task_questions']) - len(questions)} question(s) already have "
                f"{what}; searching for the other {len(questions)}",
            )
        return research(task, questions, already, "")

    def fill_gaps(task: ParastatalTask) -> dict:
        """Second, targeted search for questions that still have no verified source."""
        sources = task.get("sources", []) + task.get("known_sources", [])
        covered = covered_questions(task, services.settings)
        missing = [q for q in task["task_questions"] if q.id not in covered]
        if not missing:
            report(task["parastatal"].id, "Done: every question has what it needs")
            return {}
        report(
            task["parastatal"].id,
            f"Second search, for {len(missing)} question(s) that still lack "
            + ("a required source" if services.settings.required_sources else "a source"),
        )
        already = {s.url for s in sources}
        result = research(
            task,
            missing,
            already,
            f"A first search found sources for the other questions. These "
            f"{len(missing)} question(s) still have NO verified source"
            + (" for what they require" if services.settings.required_sources else "")
            + "; search specifically for the documents that answer them.\n"
            + _missing_note(task, services.settings, [q.id for q in missing]),
        )
        found = [x for x in result.get("sources", []) if x.verification_status == "Verified"]
        report(
            task["parastatal"].id, f"Done: the second search added {len(found)} verified source(s)"
        )
        return result

    def vet_with_assessor_budget(p, run, candidates, own, settings):
        """The source assessor on the pages the decision tool kept, a few at a time, each group checked against two caps
        (this agency's, this run's) BEFORE it starts. The cost is an ESTIMATE (costs.ASSESSOR_USD_PER_PAGE a page): the
        assessor's real spend is on the usage page. Pages after a refusal are returned as not assessed."""
        from asics_agent.costs import ASSESSOR_USD_PER_PAGE
        from asics_agent.gemini import BudgetExceeded
        from asics_agent.gemini_decisions import Spend

        agency = Spend(settings.site_assess_budget_agency_usd)
        total = page_decisions.run_spend(run.run_id, "assessor", settings.site_assess_budget_run_usd)
        size = max(1, int(settings.check_workers))
        vetted, left = [], []
        for i in range(0, len(candidates), size):
            group = candidates[i : i + size]
            need = ASSESSOR_USD_PER_PAGE * len(group)
            try:
                agency.reserve_check(need)
                total.reserve_check(need)
            except BudgetExceeded:
                left = candidates[i:]
                break
            vetted += vet_many(
                services, run, p, group,
                provenance="fetched_page",
                allowed_urls={c.url for c in candidates},
                label="Opening the pages the decision tool kept",
                own_hosts=own,
            )  # fmt: skip
            for _ in group:
                agency.add(ASSESSOR_USD_PER_PAGE)
                total.add(ASSESSOR_USD_PER_PAGE)
        stats = {
            "usd": round(agency.spent, 2), "pages": agency.calls, "cap_agency": agency.max_usd,
            "run_usd": round(total.spent, 2), "cap_run": total.max_usd,
        }
        return vetted, left, stats

    def run_site_crawl(
        task: ParastatalTask,
        budget: "site_crawl.CrawlBudget",
        menu_urls: tuple[str, ...] = (),
        menu_rows: tuple[Source, ...] = (),
        menu_count: int = 0,
    ) -> tuple[str, list[Issue], list[Source]]:
        """The site crawl (crawl/): a priority pass, then breadth-first, through the fetch chain, resumable,
        within its caps and the shared budget. It starts from the pages the menu pass opened (`menu_urls`, read
        again from the shared cache, never fetched twice). Then the pages worth a row are chosen by rules
        (crawl/promote.py) and go through the same page check and source assessor as the menu rows.
        Returns the SITE-CRAWL note for the home page row, the Needs Attention lines and the new rows.

        Scanned PDFs are never sent for model reading from here: the chain gets scan_reading_budget_usd 0, so a
        scan is recorded in Site Pages as "needs human read" and nothing is queued."""
        settings, p, run = page_decisions.effective(services.settings), task["parastatal"], task["run"]
        if settings.site_decisions:
            page_decisions.require_ready(settings)  # the tool is on and cannot run: stop here, never fall back to the old rules
        rows = task.get("sources", []) + task.get("known_sources", []) + list(menu_rows)
        own = own_domains(p, rows)
        own_site = site_of(p.official_website)
        config = budget.deep_config(CrawlConfig.from_settings(settings))
        if config is None:
            note = "the time budget was used by the menu pass"
            report(p.id, f"Site crawl: not started, {note}")
            return (
                "",
                [Issue(phase="links", severity="warning", ref=p.id, message=f"Site crawl: {note}")],
                [],
            )
        no_scans = dataclasses.replace(settings, scan_reading_budget_usd=0.0)
        fetch = site_crawl.chain_fetcher(
            no_scans, services.http, Path(run.cache_dir),
            official_hosts={own_site} - {""}, own_hosts=own,
        )  # fmt: skip
        report(
            p.id,
            f"Site crawl: starting at {p.official_website} (caps {config.pages} pages, {config.minutes:.1f} min left)",
        )
        # only the home page's own site and its sub-domains: another domain an agency uses (a shared platform)
        # is not crawled as its own until Stage 2b tags it. No Citation Sheet address is a seed: the team's rows
        # are never used to steer the crawl; the menu pages are.
        result, db = site_crawl.crawl_agency(
            no_scans, run.workspace, p.id, p.official_website, set(), fetch, client=services.http,
            config=config, citation_urls=[], seeds=[Seed(u, "menu") for u in menu_urls],
        )  # fmt: skip
        cov = result.coverage
        decided = None
        if settings.site_decisions:
            # which pages become rows: the decision tool (crawl/page_decisions.py); the rules of promote.py are not used
            decided = page_decisions.choose_pages(
                db, rows, parastatal=p, settings=settings, run_id=run.run_id, cache_dir=run.cache_dir,
                client_factory=services.decision_client_factory,
            )  # fmt: skip
            done = site_promote.PromotionResult(
                promoted=decided.promoted, cut=decided.over_cap, eligible=len(decided.promoted) + len(decided.over_cap)
            )
            cov.apply_promotion(menu_count, len(done.promoted), done.eligible, [c.page.url for c in done.cut], [])
            labels_db = db.decisions()
        else:
            # which pages become rows: rules only (crawl/promote.py)
            threshold = decide.load_decider().threshold
            done = site_promote.promote(
                db,
                rows,
                own_ok=lambda url: crawl_pages.same_site(url, frozenset({own_site})),
                threshold=threshold,
                topic_codes=set(crawl_pages.load_rules().topic_codes),
                per_target=settings.site_crawl_promote_per_target,
                per_agency=settings.site_crawl_promote_per_agency,
            )
            cov.apply_promotion(
                menu_count,
                len(done.promoted),
                done.eligible,
                [c.page.url for c in done.cut],
                [c.page.url for c in done.cut_topic],
            )
            labels_db = {}
        db.set("coverage", cov.to_dict())
        db.close()
        note = cov.note()
        report(p.id, note)
        severity = "info" if cov.complete else "warning"
        issues = [Issue(phase="links", severity=severity, ref=p.id, message=f"Site crawl: {note}")]
        candidates = [
            CandidateSource(
                title=e.page.title
                or e.page.anchor
                or urlparse(e.page.url).path.rsplit("/", 1)[-1]
                or e.page.url,
                url=e.page.url,
                source_type="Official Parastatal Website",
                useful_for=f"[{crawl.CRAWL_PAGE_TAG}] {e.page.title or e.page.anchor or 'page'}: "
                f"page or document found by the site crawl (depth {e.page.depth})",
                question_ids=list(decided.codes.get(e.page.url, [])) if decided else [],  # only new rows get ids
            )
            for e in done.promoted
        ]
        if decided:
            labels = {e.page.url: page_decisions.label_for(e, settings.site_decisions_model, labels_db) for e in done.promoted}
        else:
            labels = {e.page.url: e.label for e in done.promoted}
        new_sources: list[Source] = []
        not_assessed: list[CandidateSource] = []
        stats: dict = {}
        if decided:
            vetted, not_assessed, stats = vet_with_assessor_budget(p, run, candidates, own, settings)
        else:
            vetted = vet_many(
                services, run, p, candidates,
                provenance="fetched_page",
                allowed_urls={c.url for c in candidates},
                label="Opening the pages the site crawl chose",
                own_hosts=own,
            )  # fmt: skip
        for _, source, vet_issues in vetted:
            issues += vet_issues
            if source:
                if not source_requirements.tags_of(source) & source_requirements.WEBPAGE_TAGS:
                    source.useful_for = f"[{crawl.CRAWL_PAGE_TAG}] {source.useful_for}".strip()
                label = labels.get(source.url, "")
                if label and label not in (source.notes or ""):
                    source.notes = f"{source.notes} {label}".strip()
                new_sources.append(source)
        if decided:
            issues += page_decisions.needs_attention(p, settings, decided, vetted, not_assessed, stats)
        if done.cut:
            issues.append(
                Issue(phase="links", severity="info", ref=p.id,
                      message=f"Site crawl: {len(done.cut)} eligible page(s) were not added to the Citation Sheet "
                              f"(cut by the caps of {settings.site_crawl_promote_per_target} per target and "
                              f"{settings.site_crawl_promote_per_agency} per agency; see Site Pages, column Promotion)")
            )  # fmt: skip
        if cov.with_gaps:
            from asics_agent.crawl import corroborate

            for line in corroborate.lines(cov.corroboration):
                issues.append(
                    Issue(phase="links", severity="warning", ref=p.id,
                          message=f"Site crawl, priority page type not found: {line}. The zero gate stays closed "
                                  f"for a question that needs it until this is corroborated.")
                )  # fmt: skip
        if cov.seeded or cov.routes_found:
            issues.append(
                Issue(phase="links", severity="info", ref=p.id,
                      message=f"Site crawl seeds: {cov.seeded.get('queued', 0)} of {cov.seeded.get('offered', 0)} "
                              f"sitemap and menu addresses queued; {cov.routes_found} single-page-app route(s) found")
            )  # fmt: skip
        if cov.pager_open or cov.pager_listed:
            issues.append(
                Issue(phase="links", severity="warning" if cov.pager_open else "info", ref=p.id,
                      message=f"Site crawl: {cov.pagers.get('open', 0)} list page(s) show pagination or a Load More that "
                              f"was not fully followed ({cov.pagers.get('blocking', 0)} on a topic, which keeps the crawl "
                              f"incomplete): {', '.join([*cov.pager_open, *cov.pager_listed][:4])}. Open the list in a "
                              f"browser and add the missing documents by hand (Site Pages, column Pagination).")
            )  # fmt: skip
        if cov.failed:
            issues.append(
                Issue(phase="links", severity="info", ref=p.id,
                      message=f"Site crawl: {len(cov.failed)} page(s) failed (listed in Site Pages): {', '.join(cov.failed[:5])}")
            )  # fmt: skip
        for gated in cov.gated:
            issues.append(
                Issue(
                    phase="links",
                    severity="warning",
                    ref=p.id,
                    message=f"Site crawl: a page is gated, not missing: {gated}. A person must open it.",
                )
            )
        if cov.needs_human_read:
            issues.append(
                Issue(
                    phase="links",
                    severity="info",
                    ref=p.id,
                    message=(
                        f"Site crawl: {len(cov.needs_human_read)} file(s) in a format nothing can read "
                        f"(old Excel or Word, archives) need a human read: {', '.join(cov.needs_human_read[:3])}"
                    ),
                )
            )
        if cov.scans_blocking or cov.scans_not_read_low_relevance:
            issues.append(
                Issue(
                    phase="links",
                    severity="info",
                    ref=p.id,
                    message=(
                        f"Site crawl: {cov.scans_blocking + cov.scans_not_read_low_relevance} scanned PDF(s) were "
                        "not read (the site crawl never sends scans for model reading); a person must read them "
                        "(listed in Site Pages)"
                    ),
                )
            )
        return note, issues, new_sources

    def deep_on(task: ParastatalTask, own: str) -> bool:
        """Does this run crawl the confirmed website deeply? The run's option first, then the category's
        `site_crawl`. A proposed website (own == "") is never crawled."""
        opt = current_options().deep_crawl
        enabled = services.settings.site_crawl if opt is None else bool(opt)
        return bool(enabled and services.settings.unit == "parastatal" and own)

    def open_home(p, run, own: str, rows: list[Source]) -> tuple[Source | None, str]:
        """(the agency's home page row, "") or (None, the exact reason it could not be used). The same
        vet_many call as the menu links; every rule of `_home_row` still applies to the result."""
        url = (p.official_website or "").strip()
        candidate = CandidateSource(
            title=f"{p.name} — official website",
            url=url,
            source_type="Official website",
            useful_for="[WEB] Home page of the agency's confirmed official website",
            home_page=True,
        )
        results = vet_many(
            services,
            run,
            p,
            [candidate],
            provenance="website_check",  # the address came from the register or our own check
            allowed_urls={url},
            label="Opening the home page",
            own_hosts=own_domains(p, rows),
        )
        source = results[0][1] if results else None
        if source is None:
            return None, f"the home page {url} could not be tried (no address)."
        if (usable := _home_row([source], own)) is not None:
            return usable, ""
        notes = source.notes or ""
        tried = tried_in(notes)
        first = notes.split(" Tried:")[0].strip()
        if source.verification_status != "Verified":
            what = f"{source.verification_status}: {first}"
        elif marks.cannot_support_zero(source.copy_type):
            what = f"only a copy that cannot be used for a crawl ({source.copy_type})"
        elif not (source.snapshot_path or "").endswith(".html"):
            what = f"the saved copy is not an HTML page ({source.snapshot_path or 'none saved'})"
        else:
            what = "the page is not on the agency's own site"
        return None, (
            f"the home page {url} could not be used for the crawl. Result: {what}"
            + (f" Step that failed: {tried}" if tried else "")
        )[:900]

    def crawl_site(task: ParastatalTask) -> dict:
        """Open the menu links of the agency's confirmed official home page, one level deep, so the
        Citation Sheet holds the pages of its own site (links/crawl.py). The result is written in the
        Notes of the home page row: the gate allows no zero for a website question without a
        complete crawl."""
        settings, p, run = services.settings, task["parastatal"], task["run"]
        cap = settings.crawl_max_pages
        proposed = bool(p.official_website) and p.website_status == "proposed"
        own = "" if proposed else site_of(p.official_website)  # a proposed site is never crawled
        budget = site_crawl.CrawlBudget(*site_crawl.crawl_limits(page_decisions.effective(settings)))
        deep = deep_on(task, own)
        if not (settings.required_sources and cap > 0 and settings.unit == "parastatal"):
            deep_note, deep_issues, deep_sources = "", [], []
            if deep:  # no menu pass in this run: the site crawl starts from the home page alone
                deep_note, deep_issues, deep_sources = run_site_crawl(task, budget)
            if not deep_note:
                return {"issues": deep_issues} if deep_issues else {}
            home = _home_row(task.get("sources", []) + task.get("known_sources", []), own)
            if home is None:
                return {"issues": deep_issues, "sources": deep_sources}
            return {"sources": [*deep_sources, _with_note(home, deep_note)], "issues": deep_issues}

        def info(message: str, severity="info") -> dict:
            report(p.id, message)
            return {"issues": [Issue(phase="links", severity=severity, ref=p.id, message=message)]}

        if proposed:
            return info(
                f"Site crawl: the website {p.official_website} is only proposed, not confirmed, so "
                "it is not crawled. Confirm it (review screen or Parastatals sheet) and run again."
            )
        if not own:
            return info("Site crawl: no confirmed official website, so there is nothing to crawl.")
        rows = task.get("sources", []) + task.get("known_sources", [])
        home = _home_row(rows, own)
        if home is None:
            # No usable home page row yet (the source finder runs after this step): open the confirmed
            # address through the normal chain. The shared cache reuses a fresh copy of it.
            home, why = open_home(p, run, own, rows)
            if home is None:
                return info(f"Site crawl: {why}", severity="warning")
        html = Path(home.snapshot_path).read_bytes().decode("utf-8", errors="replace")
        # the link decision hook ranks the menu links (link_decider: rules); "off" keeps the old ranking exactly
        hook = (
            None
            if getattr(settings, "link_decider", "rules") == "off"
            else decide.make_decider(settings.link_decider)
        )
        plan = crawl.plan_crawl(
            html, home.url, cap, hook, agency_names=(p.name, p.id) if hook else ()
        )
        # A human-verified row never counts as a captured menu link: the crawl opens that page
        # itself (the two rows for one address are merged afterwards, keeping the flag)
        crawled = [s for s in rows if not s.human_verified]
        verified = {
            s.url
            for s in crawled
            if s.verification_status == "Verified" and not marks.cannot_support_zero(s.copy_type)
        }
        known = {s.url for s in crawled} | {home.url}
        to_open = [link for link in plan.selected if link.url not in known]
        report(
            p.id,
            f"Site crawl: {plan.menu_links} menu link(s) on the home page; opening {len(to_open)} "
            f"new one(s) (cap {cap})",
        )
        candidates = [
            CandidateSource(
                title=link.text or urlparse(link.url).path.rsplit("/", 1)[-1] or link.url,
                url=link.url,
                source_type="Official Parastatal Website",
                useful_for=f"[{crawl.CRAWL_PAGE_TAG}] {link.text or 'page'}: page linked from the "
                "menu of the official home page",
            )
            for link in to_open
        ]
        new_sources, issues = [], []
        for _, source, vet_issues in vet_many(
            services,
            run,
            p,
            candidates,
            provenance="fetched_page",
            allowed_urls={c.url for c in candidates},
            label="Opening the site's menu links",
            own_hosts=own_domains(p, rows),
        ):
            issues += vet_issues
            if source:
                if not source_requirements.tags_of(source) & source_requirements.WEBPAGE_TAGS:
                    source.useful_for = f"[{crawl.CRAWL_PAGE_TAG}] {source.useful_for}".strip()
                label = crawl.origin_label(plan, source.url)
                if label and label not in (source.notes or ""):
                    source.notes = f"{source.notes} {label}.".strip()
                new_sources.append(source)
        now_verified = verified | {
            s.url
            for s in new_sources
            if s.verification_status == "Verified" and not marks.cannot_support_zero(s.copy_type)
        }
        dead = [link for link in plan.selected if link.url not in now_verified]
        # lenient: a dead link that names no topic word is set aside; strict (the default) counts all
        lenient = settings.crawl_incomplete_on_dead_link == "lenient"
        ignored = [link.url for link in dead if lenient and not link.topic]
        failed = [link.url for link in dead if link.url not in ignored]
        note = crawl.crawl_note(
            plan, captured=len(plan.selected) - len(dead), failed=failed, ignored=ignored
        )
        issues.append(
            Issue(phase="links", severity="info", ref=p.id, message=f"Site crawl: {note}")
        )
        deep_sources: list[Source] = []
        if deep:  # after the menu pass: child links and documents, under the one shared budget
            deep_note, deep_issues, deep_sources = run_site_crawl(
                task,
                budget,
                menu_urls=tuple(link.url for link in plan.selected),
                menu_rows=tuple(new_sources),
                menu_count=len(plan.selected),
            )
            issues += deep_issues
            # the site crawl, when it ran, decides; the menu pass's rows are part of what it reports
            note = deep_note or note
        home_row = _with_note(home, note)
        report(p.id, note)
        return {"sources": [*new_sources, *deep_sources, home_row], "issues": issues}

    def coverage_report(task: ParastatalTask) -> dict:
        """Needs Attention lines for what the questions still lack after both searches: one line
        per agency and missing document (the question codes it affects), and one per required
        source that is in the sheet but did not open."""
        settings = services.settings
        p = task["parastatal"]
        sources = task.get("sources", []) + task.get("known_sources", [])
        human = human_verified_issues(p, sources) + fetch_issues(p, sources, settings)
        if not settings.required_sources:
            return {"issues": human} if human else {}
        questions = task.get("task_questions", [])
        _, missing, unopened = source_requirements.coverage(
            questions, p, sources, rule=cutoff.rule_from(settings)
        )
        order = {q.id: i for i, q in enumerate(questions)}

        def codes(ids):
            return ", ".join(sorted(set(ids), key=lambda i: order.get(i, 0)))

        issues = list(human)
        for tag, ids in missing.items():
            name = source_requirements.DOCUMENT_NAMES.get(tag, tag)
            if tag == "SITECRAWL":
                state, text = source_requirements.crawl_status(p, sources)
                name += ". " + (
                    text
                    if text
                    else "The crawl did not run: no confirmed official website, or its home page "
                    "did not open"
                )
            how = (
                "Run Step 1 again, or add the pages of the website as team rows."
                if tag in ("SITECRAWL", "WEBPAGE")
                else "Add it to the Citation Sheet (or save a copy of the document) and run Step 1 again."
            )
            issues.append(
                Issue(
                    phase="links",
                    severity="warning",
                    ref=p.id,
                    audience="team",
                    message=f"{p.name}: missing required source: {name}. A score of 0 is not "
                    f"allowed without it. Questions affected: {codes(ids)}. {how}",
                )
            )
        by_id = {s.citation_id: s for s in sources if s.citation_id}
        for cid, ids in unopened.items():
            row = by_id.get(cid)
            what = f" ({row.title[:70]}, {row.url})" if row else ""
            issues.append(
                Issue(
                    phase="links",
                    severity="warning",
                    ref=p.id,
                    audience="team",
                    message=f"{p.name}: a required source is in the Citation Sheet but did not "
                    f"open: {cid}{what}. Questions affected: {codes(ids)}. Open it in a browser, "
                    "save the page as PDF and add it as a team row.",
                )
            )
        if issues:
            report(p.id, f"{len(issues)} required document(s) still missing or unopened")
        return {"issues": issues}

    def load_saved(task: ParastatalTask) -> dict:
        """A resume: this agency was already researched and nothing that matters changed. Its saved rows come back, no call."""
        saved = run_state.saved_agency(task, services.settings, current_options())
        report(task["parastatal"].id, "Reused the saved research of an earlier run (nothing was searched or checked again)")
        return {"sources": saved["sources"], "issues": saved["issues"], "tool_urls": saved["tool_urls"]}

    def save_agency(task: ParastatalTask) -> dict:
        """The agency's research is done: save its rows now, before anything later in the run can fail."""
        run_state.save_agency(
            task, services.settings, current_options(),
            sources=task.get("sources", []), issues=task.get("issues", []), tool_urls=task.get("tool_urls", []),
        )  # fmt: skip
        return {}

    def start_here(task: ParastatalTask) -> str:
        return "load_saved" if run_state.saved_agency(task, services.settings, current_options()) else "retest_existing"

    graph = StateGraph(ParastatalTask, output_schema=ParastatalTaskOutput)
    graph.add_node("load_saved", load_saved)
    graph.add_node("retest_existing", retest_existing)
    graph.add_node("crawl_site", crawl_site)
    graph.add_node("discover_sources", discover_sources)
    graph.add_node("fill_gaps", fill_gaps)
    graph.add_node("coverage_report", coverage_report)
    graph.add_node("save_agency", save_agency)
    graph.add_conditional_edges(START, start_here, ["load_saved", "retest_existing"])
    graph.add_edge("load_saved", END)
    graph.add_edge("retest_existing", "crawl_site")
    graph.add_edge("crawl_site", "discover_sources")
    graph.add_edge("discover_sources", "fill_gaps")
    graph.add_edge("fill_gaps", "coverage_report")
    graph.add_edge("coverage_report", "save_agency")
    graph.add_edge("save_agency", END)
    return graph.compile(name="links_agent")
