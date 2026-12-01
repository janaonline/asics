"""Step 3, AI scoring: the question-scorer agent fills the same workbook cells an intern would.

Step 3 comes after Step 2. For each question and agency in a city, the agent gets the Step 2
answer and the reviewed Citation Sheet (no web research), and gives the inputs the row above
each column asks for (e.g. YES / NO), the Citation ID it relied on and a word-for-word quote.
They are written into the AI copy of the category's workbook (scoring/2027/ai/<SCORING_CODE>_ai.xlsx),
whose formulas compute the points exactly as for people's scores.

Evidence rules, enforced in code (not just asked of the model):
- a city is scored only when Step 2 has answered it after the last change to its Sources
  workbook;
- when Step 2 found no evidence for a question, the AI isn't asked: the row is left for a
  person, with what evidence is missing;
- the Citation ID must be a reviewed, verified Citation Sheet row for that agency, and the
  quote must appear word for word in its saved text; otherwise the inputs are discarded;
- the document name and link are copied from the Citation Sheet, never written by the AI;
- every input must be one of the column's allowed values (or a number, as instructed).
Every row is logged to scoring/2027/ai/runs/<run>.jsonl (the audit trail).
"""

import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from openpyxl import load_workbook
from pydantic import BaseModel, Field

from asics_agent import cutoff, reason_codes, source_requirements
from asics_agent.bank_version import settings_version, write_sidecar
from asics_agent.categories import ULG_UNIT_ID, agent_for
from asics_agent.keep_awake import keep_awake
from asics_agent.links.text import locate_quote, rank_chunks
from asics_agent.llm import CallFailed, call_json
from asics_agent.models import ALL_PARASTATALS, HUMAN_VERIFIED_MARK
from asics_agent.scoring.human import (
    _code_matches,
    _input_problem,
    city_of,
    match_cities,
)
from asics_agent.scoring.name_resolution import split_label
from asics_agent.scoring.phase2 import (
    NO_EVIDENCE,
    CityEvidence,
    StepTwoAnswer,
    bank_ids,
    load_evidence,
    phase2_status,
)
from asics_agent.scoring.recalc import RecalcUnavailable, recalculate
from asics_agent.scoring.template import CategoryTemplate, QuestionSheet
from asics_agent.tools import ToolContext

SOURCE_CHARS = 20000
SCORED_FILE = "scored_cities.json"


class ScoreReply(BaseModel):
    inputs: dict[str, str | float | int | None] = Field(default_factory=dict)
    citation_id: str = ""
    quote: str = ""
    chapter: str = ""
    provision: str = ""
    clause: str = ""
    comments: str = ""
    confidence: Literal["high", "medium", "low"] = "low"
    # Only for a scoring template (scoring/template_scoring.py): the points where the template's
    # Score is typed, and the period the evidence is about
    score: float | int | str | None = None
    latest_information: str = ""
    # The methodology level or part the inputs rest on (e.g. "2.5", "Part A"); checked in code
    band: str = ""


@dataclass
class Task:
    code: str
    label: str
    city: str  # register name
    state: str
    agency: str  # agency ID


@dataclass
class ScoredCell:
    task: Task
    values: dict[int, object]  # column -> value to write
    log: dict
    outcome: str = "scored"  # "scored" | "needs_person" | "failed"
    kind: str = ""  # why it needs a person: a key of REASONS
    detail: str = ""  # the reason in full


@dataclass
class AIRunReport:
    path: Path
    scored: int = 0  # every input filled from checked evidence
    needs_person: int = 0  # no evidence in Step 2, or a check failed: left for a person
    failed: int = 0  # the call itself failed: run again
    cities: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    log_path: Path | None = None
    reasons: dict[str, int] = field(default_factory=dict)  # REASONS key -> rows
    reason_codes: dict[str, int] = field(
        default_factory=dict
    )  # reason_codes.REASON_CODES -> blank rows


def ai_file(scoring_dir: Path, scoring_code: str) -> Path:
    return scoring_dir / "ai" / f"{scoring_code}_ai.xlsx"


def scored_cities(scoring_dir: Path, scoring_code: str) -> dict[str, str]:
    """{city: when the AI last scored it (ISO time)}."""
    path = scoring_dir / "ai" / SCORED_FILE
    try:
        return json.loads(path.read_text()).get(scoring_code, {})
    except (OSError, ValueError):
        return {}


def _mark_scored(scoring_dir: Path, scoring_code: str, cities: list[str]) -> None:
    path = scoring_dir / "ai" / SCORED_FILE
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    now = datetime.now().isoformat(timespec="seconds")
    data.setdefault(scoring_code, {}).update({c: now for c in cities})
    path.write_text(json.dumps(data, indent=2))


def question_details(template: CategoryTemplate, cache_dir: Path) -> dict[str, dict[str, str]]:
    """{code: {detail label: text}} from a calculated copy of the template (the details are
    formulas that look the question up in the questions list)."""
    copy = cache_dir / f"values_{template.path.name}"
    if not copy.exists() or copy.stat().st_mtime < template.path.stat().st_mtime:
        cache_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template.path, copy)
        try:
            recalculate(copy, cache_dir)
        except RecalcUnavailable:
            pass  # fall back to whatever plain text the sheets hold
    wb = load_workbook(copy, data_only=True)
    details = {}
    for code, sheet in template.questions.items():
        ws = wb[sheet.sheet]
        details[code] = {
            label: str(ws.cell(row=r, column=2).value or "").strip()
            for label, r in sheet.details.items()
            if label != "Question Code"
        }
    return details


def plan_tasks(
    template: CategoryTemplate, register, settings, codes=None, cities=None
) -> tuple[list[Task], list[str], list[str]]:
    """(tasks, cities ready for Step 3, problems). Only cities Step 2 has answered."""
    mapping, problems = match_cities(template.labels, register)
    by_name = {c.name: c for c in register.values()}
    wanted = {c.casefold() for c in cities or []}
    chosen = [c for c in dict.fromkeys(mapping.values()) if not wanted or c.casefold() in wanted]
    ready = []
    for city in chosen:
        status = phase2_status(settings, city)
        if status.ready:
            ready.append(city)
        else:
            problems.append(f"{city} isn't ready for Step 3: {status.reason}")
    tasks = []
    for code, sheet in template.questions.items():
        if codes and not any(_code_matches(code, pattern) for pattern in codes):
            continue
        for label in sheet.rows:
            city = mapping.get(city_of(label))
            if city in ready:  # "City – Agency" rows, or the city government itself
                agency = split_label(label)[1] or ULG_UNIT_ID
                tasks.append(Task(code, label, city, by_name[city].state, agency))
    return tasks, ready, problems


def _applies(ws, sheet: QuestionSheet, row: int) -> bool:
    from asics_agent.scoring.human import _applies as applies

    return applies(ws, sheet, row)


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _full_text(source) -> str:
    return Path(source.content_path).read_text(encoding="utf-8") if source.content_path else ""


def _prompt(
    task: Task,
    sheet: QuestionSheet,
    details: dict[str, str],
    answer: StepTwoAnswer,
    sources,
    zero: str = "",
    human: bool = False,
) -> str:
    lines = [f"City: {task.city}", f"State: {task.state}", f"Agency: {task.agency}", ""]
    lines += [f"QUESTION {task.code}"]
    lines += [f"{label}: {text}" for label, text in details.items() if text]
    if scale := methodology_scale(details):
        top, maximum = scale
        lines += [
            "",
            f"SCALE: the methodology's bands go up to {top:g}, but this question's Max Score "
            f"is {maximum:g}. Decide the band from the methodology, then enter "
            f"band x {maximum:g}/{top:g} (e.g. {top:g} -> {maximum:g}).",
        ]
    if zero:
        lines += ["", zero.rstrip()]
    lines += ["", "INPUT COLUMNS (fill each one):"]
    for spec in sheet.inputs:
        allowed = f" Allowed values: {' / '.join(spec.options)}." if spec.options else ""
        lines.append(f'- "{spec.header}": {spec.instruction}.{allowed}')
    lines += [
        "",
        "STEP 2 ANSWER",
        f"Status: {answer.status}",
        f"Answer: {answer.answer}",
        f"Citation ID: {answer.citation_id or '(none)'}",
        f"Quoted evidence: {answer.evidence or '(none)'}",
        f"Notes: {answer.notes}",
        "",
        "CITATION SHEET SOURCES FOR THIS AGENCY: "
        + ", ".join(
            f"{s.citation_id} ({s.title})"
            + (" [HUMAN-VERIFIED]" if human and s.human_verified else "")
            for s in sources
        ),
    ]
    cited = next((s for s in sources if s.citation_id == answer.citation_id), None)
    if cited:
        query = " ".join([*details.values(), answer.evidence])
        text, _ = rank_chunks(_full_text(cited), query, SOURCE_CHARS)
        mark = f" [{HUMAN_VERIFIED_MARK}]" if human and cited.human_verified else ""
        lines += ["", f"=== CITATION {cited.citation_id}: {cited.title} ==={mark}", text]
    return "\n".join(lines)


# Why a row was left for a person, in plain words (the to-do sheet and the summary use these).
REASONS = {
    "no_evidence": "Step 2 found no evidence: a source needs to be found and added",
    "no_answer": "Step 2 has no answer for this question and agency",
    "mismatch": "Step 2 answered a different question under this code: the scoring workbook "
    "and the question bank don't match",
    "citation_changed": "Step 2's citation is not a verified row marked for use in the current "
    "Citation Sheet (removed, unticked, failed its re-check, or another agency's)",
    "check_failed": "The AI's citation or quote failed the check",
    "undecided": "The citation didn't settle every input",
    "cutoff": "The cited source is not usable for a Law/Policy question (dated after the "
    "cut-off, a Bill or draft, or undated and blocked): a person decides",
    "off_level": "The AI's score was not one of the question's allowed scores: not written",
    "scale_mismatch": "The methodology's levels are above the question's Max Score (scale mismatch): not written, left for a person",
    "years": "Fewer years of figures were found than the template needs (at least 2)",
    "template_problem": "The template has a problem (a header the AI cannot read): fix it",
    "failed": "The AI call failed: run Step 3 again",
    "zero_gate": "A score of 0 needs every source the question requires, and they are not all "
    "present and clear (see the note): a person decides",
}
_KIND_BY_START = [
    ("Step 2 has no answer", "no_answer"),
    ("The scoring workbook's question", "mismatch"),
    ("Step 2 found no evidence", "no_evidence"),
    ("Step 2 cited", "citation_changed"),
    ("Cut-off", "cutoff"),
    ("Zero not allowed", "zero_gate"),
    ("The AI", "check_failed"),
]


def same_question(a: str, b: str) -> bool:
    """Is this the same question, allowing for small wording edits between versions?"""
    from difflib import SequenceMatcher

    # A sub-question sheet may show "main question >:< sub-question": compare the sub-question.
    a, b = _normalise(a.split(">:<")[-1]), _normalise(b.split(">:<")[-1])
    # Measured on the Parastatal and UPD banks: rewordings of the same question score 0.72+,
    # different questions under the same code score 0.33 or less.
    # autojunk off: with it on, texts of 200+ characters get a falsely low ratio.
    return a == b or SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.6


# A band written inline, e.g. "...Act.10 — ULG approval... 7.5 — formal consultation...".
# Only en/em dashes count, so ranges such as "3-5 years" aren't read as bands.
_INLINE_BAND = re.compile(r"(?<!\d)(?<!\d[.,])(\d+(?:\.\d+)?)\s*[—–]\s")


_SCORE_WHERE = re.compile(r"\bScore\s+(\d+(?:\.\d+)?)\s+(?:where|if|when)\b", re.I)


def methodology_scale(details: dict[str, str]) -> tuple[float, float] | None:
    """(top band, Max Score) when the methodology's bands go above the Max Score, e.g.
    UPD 1a: bands 10 / 7.5 / 5 / 2.5 / 0 against a Max Score of 5."""
    from asics_agent.scoring.bands import LEVEL as _LEVEL

    try:
        maximum = float(details.get("Max Score", ""))
    except ValueError:
        return None
    text = details.get("Detailed Methodology", "")
    found = _LEVEL.findall(text) + _INLINE_BAND.findall(text) + _SCORE_WHERE.findall(text)
    bands = [float(v) for v in found]
    top = max(bands, default=0)
    return (top, maximum) if maximum > 0 and top > maximum else None


def _on_max_scale(value, spec, scale) -> tuple[object, str]:
    """A number given on the methodology's scale (above the Max Score) converted to the
    Max Score, proportionally, with a note for the program team to confirm."""
    if scale is None or spec.kind not in ("number", "whole_number") or spec.options:
        return value, ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value, ""
    top, maximum = scale
    if maximum < number <= top:
        converted = round(number * maximum / top, 4)
        return converted, (
            f"Converted from the methodology's band {number:g} of {top:g} to {converted:g} of "
            f"{maximum:g} (proportional; for the program team to confirm)."
        )
    return value, ""


def _for_person(task: Task, sheet: QuestionSheet, reason: str, log: dict) -> ScoredCell:
    log["left_for_person"] = reason
    kind = next((k for start, k in _KIND_BY_START if reason.startswith(start)), "check_failed")
    code = reason_codes.for_kind(kind, reason)
    log["reason_code"] = code
    values = {sheet.comments_column: f"AI: left for a person. {reason}"}
    cell = ScoredCell(task, values if sheet.comments_column else {}, log, "needs_person")
    cell.kind, cell.detail = kind, reason
    return cell


def check_step2(
    code: str, agency: str, asked: str, evidence: CityEvidence, log: dict
) -> tuple[StepTwoAnswer | None, list, str | None]:
    """The checks before the model is asked (shared by every Step 3 path): (answer, the agency's
    reviewed sources, None), or (answer or None, [], why a person must score it)."""
    answer = evidence.answers.get((agency, re.sub(r"[\s\-]", "", code)))  # "UPD 1a" = UPD1a
    if answer is None:
        return (
            None,
            [],
            "Step 2 has no answer for this question and agency "
            "(was the agency added after Step 2?).",
        )
    log["step2_status"] = answer.status
    log["step2_answer"] = answer.answer[:1500]
    if asked and answer.question and not same_question(asked, answer.question):
        return (
            answer,
            [],
            f"The scoring workbook's question {code} (\"{asked[:120]}\") isn't the "
            f'question Step 2 answered under that code ("{answer.question[:120]}"). Build '
            "the scoring workbook from the same question bank as Steps 1 and 2.",
        )
    if answer.status in NO_EVIDENCE or not answer.citation_id:
        needed = f" Source needed: {answer.source_needed}" if answer.source_needed else ""
        status = answer.status or "no status"
        return answer, [], f"Step 2 found no evidence ({status}).{needed}"
    sources = [c for c in evidence.citations if c.parastatal_id in (agency, ALL_PARASTATALS)]
    if not any(s.citation_id == answer.citation_id for s in sources):
        return (
            answer,
            [],
            f"Step 2 cited {answer.citation_id}, but {answer.citation_id} is not a verified row "
            f"marked for use for {agency} in the current Sources workbook (it was removed, "
            "unticked, failed its re-check, or belongs to another agency). Run Step 2 again.",
        )
    return answer, sources, None


def zero_gate(settings, code: str, agency: str, answer, evidence: CityEvidence):
    """(requirement, decision, checked) for the zero gate in Step 3, or (requirement, None, False)
    when it does not apply (setting off, no zero rule, agency not found). The decision is made again
    from the agency's Citation Sheet and the full text of its required documents: `checked` is True
    when Step 2 marked the answer ZERO-CHECKED."""
    if not settings.required_sources:
        return None, None, False
    req = source_requirements.required_for(code)
    parastatal = evidence.parastatals.get(agency)
    if req is None or not req.has_zero_rule or parastatal is None:
        return req, None, False
    rows = [c for c in evidence.all_citations if c.parastatal_id in (agency, ALL_PARASTATALS)]
    decision = source_requirements.decide_zero(
        req,
        parastatal,
        rows or evidence.citations,
        rule=cutoff.rule_from(settings),
        policy=getattr(settings, "missing_required_source_policy", "block"),
    )
    return req, decision, source_requirements.ZERO_CHECKED in (answer.notes or "")


def is_zero(value) -> bool:
    try:
        return float(value) == 0
    except (TypeError, ValueError):
        return False


def check_reply_evidence(reply, sources: list, agency: str, *, zero_checked: bool = False):
    """(source, its full text, None), or (None, "", why the AI's answer is discarded): the
    citation must be a reviewed row for the agency and the quote must be word for word in it.
    For a row Step 2 marked ZERO-CHECKED (nothing found in every required source) the quote may be
    empty: the citation must still be a usable row of the agency."""
    source = next((s for s in sources if s.citation_id == reply.citation_id.strip()), None)
    full = _full_text(source) if source else ""
    if source is None:
        return (
            None,
            "",
            f'The AI cited "{reply.citation_id}", which isn\'t a '
            f"reviewed Citation Sheet row for {agency}. Its answer was "
            f"discarded. AI comments: {reply.comments}",
        )
    if zero_checked and not reply.quote:
        return source, full, None
    if not reply.quote or _normalise(reply.quote) not in _normalise(full):
        return (
            None,
            "",
            f"The AI's quote couldn't be found word for word in "
            f"{source.citation_id}, so its answer was discarded. AI comments: "
            f"{reply.comments}",
        )
    return source, full, None


def score_one(
    services, task: Task, sheet: QuestionSheet, details: dict[str, str], evidence: CityEvidence
) -> ScoredCell:
    log = {
        "code": task.code,
        "row": task.label,
        "question": details.get("Question", ""),
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    answer, sources, reason = check_step2(
        task.code, task.agency, details.get("Question", ""), evidence, log
    )
    if reason:
        return _for_person(task, sheet, reason, log)
    req, decision, marked = zero_gate(services.settings, task.code, task.agency, answer, evidence)
    if marked and decision is not None and not decision.allowed:
        return _for_person(task, sheet, f"Zero not allowed: {decision.note}", log)
    checked_zero = bool(marked and decision is not None and decision.allowed)
    ctx = ToolContext(services=services, citations=sources)
    try:
        reply, _, _ = call_json(
            services,
            agent_for(services.settings, "score"),
            _prompt(
                task,
                sheet,
                details,
                answer,
                sources,
                source_requirements.zero_block(req, decision, step=3),
                services.settings.human_verified_sources,
            ),
            ScoreReply,
            tool_context=ctx,
        )
    except Exception as exc:  # one failed row must not stop the others
        reason = str(exc) if isinstance(exc, CallFailed) else f"error: {type(exc).__name__}"
        log["error"] = f"{type(exc).__name__}: {exc}"
        values = {sheet.comments_column: f"AI: not scored ({reason}). Run Step 3 again."}
        return ScoredCell(
            task, values if sheet.comments_column else {}, log, "failed", "failed", reason
        )
    log.update(reply.model_dump(), tools_used=ctx.log)

    # The evidence must be a real Citation Sheet row, quoted word for word.
    source, full, reason = check_reply_evidence(
        reply, sources, task.agency, zero_checked=checked_zero
    )
    if reason:
        return _for_person(task, sheet, reason, log)

    values, notes = {}, []
    if checked_zero:
        notes.append(f"Zero allowed by the required-source check. {decision.note}")
    for spec in sheet.inputs:
        value = reply.inputs.get(spec.header, "")
        if value in (None, ""):
            notes.append(f'"{spec.header}" left blank: the Citation Sheet doesn\'t decide it.')
            continue
        if isinstance(value, str) and spec.options:
            value = next(
                (o for o in spec.options if o.casefold() == value.strip().casefold()), value.strip()
            )
        value, converted = _on_max_scale(value, spec, methodology_scale(details))
        if converted:
            notes.append(converted)
        if problem := _input_problem(sheet, spec.column, value):
            notes.append(f'"{spec.header}" left blank: the AI gave "{value}", which {problem}.')
            continue
        values[spec.column] = _number_or_text(value)
    page, heading = locate_quote(full, reply.quote)
    found = {  # from the Citation Sheet and the saved text, not from the AI
        "Act Name/Web name/Doc name": f"{source.title} [{source.citation_id}]",
        "Link": source.url,
        "Page Number": str(page) if page else "",
        "Chapter": reply.chapter or (heading or ""),
        "Provision": reply.provision,
        "Clause": reply.clause,
    }
    for header, column in sheet.evidence.items():
        if found.get(header):
            values[column] = found[header]
    if sheet.comments_column:
        text = [
            (
                "Source human-verified. "
                if services.settings.human_verified_sources and source.human_verified
                else ""
            )
            + f"AI ({reply.confidence} confidence), from Step 2 answer ({answer.status}) and "
            f"{source.citation_id}: {reply.comments}".strip(),
            f'Quote: "{reply.quote}"',
            *notes,
        ]
        values[sheet.comments_column] = "\n".join(text)
    if all(i.column in values for i in sheet.inputs):
        return ScoredCell(task, values, log, "scored")
    return ScoredCell(task, values, log, "needs_person", "undecided", " ".join(notes))


REVIEW_SHEET = "Scores (start here)"
OLD_REVIEW_SHEETS = ("AI scoring",)
YOUR_SCORE, YOUR_COMMENTS = "★ Your score", "★ Your comments"
REVIEW_COLUMNS = [
    "Question",
    "Row",
    "Question text",
    "AI score",
    "Max score",
    YOUR_SCORE,
    YOUR_COMMENTS,
    "Agrees with AI?",
    "Final score",
    "Score used",
    "Status",
    "Step 2 status",
    "Step 2 answer",
    "Citation",
    "Link",
    "Quote",
    "AI's reasoning",
    "Why left for a person",
]
AI_POINTS = "AI points"  # added to each question sheet: the AI's own points, kept apart
BACK_LINK = "← Back to Scores (start here)"
EXPERT = "Expert (overrides AI)"
LINES_SHOWN = 6  # each review row shows this many lines; the full text stays in the cell


def _letter(name: str) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(REVIEW_COLUMNS.index(name) + 1)


def _link_your_scores(wb, template: CategoryTemplate) -> dict[str, int]:
    """Make each question sheet's Points use the person's score where they entered one.

    The AI's points (the experts' formula on the AI's inputs) move to an "AI points" column;
    Points becomes: your score from Scores (start here) if there is one, else the AI's. So the
    summary, city and ASICS totals follow people's scores, live in Excel. Returns
    {question code: AI points column}."""
    from openpyxl.utils import get_column_letter

    review = f"'{REVIEW_SHEET}'"
    yours = f"{review}!${_letter(YOUR_SCORE)}:${_letter(YOUR_SCORE)}"
    codes, labels = f"{review}!$A:$A", f"{review}!$B:$B"
    columns = {}
    for code, sheet in template.questions.items():
        if not sheet.points_column or sheet.sheet not in wb.sheetnames:
            continue
        ws = wb[sheet.sheet]
        heads = {
            str(ws.cell(row=sheet.header_row, column=c).value or "").strip(): c
            for c in range(1, ws.max_column + 1)
        }
        _back_link(ws, sheet)
        if AI_POINTS in heads:  # already linked (an earlier run)
            columns[code] = heads[AI_POINTS]
            continue
        helper = ws.max_column + 1
        ws.cell(row=sheet.header_row - 1, column=helper, value="AUTO - DO NOT ENTER")
        ws.cell(row=sheet.header_row, column=helper, value=AI_POINTS)
        h, p = get_column_letter(helper), sheet.points_column
        for r in sheet.rows.values():
            ws.cell(row=r, column=helper, value=ws.cell(row=r, column=p).value)
            ws.cell(
                row=r,
                column=p,
                value=(
                    f'=IF(COUNTIFS({codes},$B$1,{labels},$A{r},{yours},">=0")>0,'
                    f"SUMIFS({yours},{codes},$B$1,{labels},$A{r}),{h}{r})"
                ),
            )
        columns[code] = helper
    return columns


def _back_link(ws, sheet: QuestionSheet) -> None:
    """A link in row 1 of a question sheet back to the review sheet."""
    from openpyxl.styles import Font
    from openpyxl.worksheet.hyperlink import Hyperlink

    cell = ws.cell(row=1, column=max(sheet.points_column or 0, 5))
    cell.value = BACK_LINK
    cell.hyperlink = Hyperlink(
        ref=cell.coordinate, location=f"'{REVIEW_SHEET}'!A1", display=BACK_LINK
    )
    cell.font = Font(color="1F4E9C", underline="single", bold=True)


def _row_height(values: list, widths: list[float]) -> float:
    """Points for a review row: enough for the longest cell, up to LINES_SHOWN lines."""
    lines = 1
    for value, width in zip(values, widths, strict=False):
        text = str(value or "")
        if text.startswith("="):
            continue
        per_line = max(int(width * 1.15), 1)  # characters per line at this column width
        need = sum(max(1, -(-len(part) // per_line)) for part in text.split("\n"))
        lines = max(lines, min(need, LINES_SHOWN))
    return 15 * lines + 3


def _review_rows(ws) -> dict[tuple[str, str], dict]:
    """Rows of an existing review sheet, by (question, row), as {column name: value}."""
    header = [str(c.value or "") for c in ws[1]]
    rows = {}
    for values in ws.iter_rows(min_row=2, values_only=True):
        if values and values[0]:
            rows[(str(values[0]), str(values[1]))] = dict(zip(header, values, strict=False))
    return rows


def _summary_sheet(
    wb, template: CategoryTemplate, results: list[ScoredCell], details: dict | None = None
) -> None:
    """The one sheet the team works from: every question and row the AI has handled, with
    the AI's score and why, the Step 2 answer and citation behind it, and highlighted columns
    for a person's own score and comments (kept when the AI scores again)."""
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.hyperlink import Hyperlink

    details = details or {}
    ai_points = _link_your_scores(wb, template)
    rows: dict[tuple[str, str], dict] = {}
    for name in (REVIEW_SHEET, *OLD_REVIEW_SHEETS):
        if name in wb.sheetnames:
            rows.update(_review_rows(wb[name]))
            wb.remove(wb[name])
    for cell in results:
        sheet = template.questions[cell.task.code]
        found = {h: cell.values.get(c, "") for h, c in sheet.evidence.items()}
        log, key = cell.log, (cell.task.code, cell.task.label)
        before = rows.get(key, {})
        rows[key] = {
            "Question": cell.task.code,
            "Row": cell.task.label,
            "Question text": log.get("question", ""),
            "Max score": details.get(cell.task.code, {}).get("Max Score", ""),
            YOUR_SCORE: before.get(YOUR_SCORE),  # a person's entries are never overwritten
            YOUR_COMMENTS: before.get(YOUR_COMMENTS),
            "Status": "Left for a person" if cell.kind else "Scored by AI",
            "Step 2 status": log.get("step2_status") or "(no answer)",
            "Step 2 answer": log.get("step2_answer", ""),
            "Citation": found.get("Act Name/Web name/Doc name", ""),
            "Link": found.get("Link", ""),
            "Quote": log.get("quote", "") if cell.kind in ("", "undecided") else "",
            "AI's reasoning": log.get("comments", ""),
            "Why left for a person": REASONS.get(cell.kind, "")
            + (f". {cell.detail}" if cell.detail else ""),
        }
    order = {
        (code, label): (i, j)
        for i, (code, sheet) in enumerate(template.questions.items())
        for j, label in enumerate(sheet.rows)
    }
    ws = wb.create_sheet(REVIEW_SHEET, 0)
    ws.append(REVIEW_COLUMNS)
    for r, key in enumerate(sorted(rows, key=lambda k: order.get(k, (10**6, 0))), start=2):
        row = rows[key]
        sheet = template.questions.get(key[0])
        if sheet and key[0] in ai_points and key[1] in sheet.rows:  # live from the workbook
            row["AI score"] = (
                f"=IFERROR('{sheet.sheet}'!{get_column_letter(ai_points[key[0]])}"
                f'{sheet.rows[key[1]]},"")'
            )
        ai, yours = f"{_letter('AI score')}{r}", f"{_letter(YOUR_SCORE)}{r}"
        row["Agrees with AI?"] = (
            f'=IF(OR({yours}="",NOT(ISNUMBER({ai}))),"",IF(ABS({yours}-{ai})<0.001,"Yes","No"))'
        )
        row["Final score"] = f"=IF(ISNUMBER({yours}),{yours},{ai})"  # what the totals use
        row["Score used"] = (
            f'=IF(ISNUMBER({yours}),"{EXPERT}",IF(ISNUMBER({ai}),"AI","Not scored yet"))'
        )
        ws.append([row.get(c) for c in REVIEW_COLUMNS])
        if sheet and sheet.sheet in wb.sheetnames:  # click the code to open its sheet
            link = ws.cell(row=r, column=1)
            link.hyperlink = Hyperlink(
                ref=link.coordinate, location=f"'{sheet.sheet}'!A1", display=str(key[0])
            )
            link.font = Font(color="1F4E9C", underline="single")
    widths = [9, 24, 50, 9, 8, 12, 30, 10, 9, 14, 16, 20, 60, 36, 30, 50, 70, 50]
    yellow = PatternFill("solid", fgColor="FFF2B3")
    for c, (head, width) in enumerate(zip(ws[1], widths, strict=True), start=1):
        head.font, head.fill = Font(bold=True), PatternFill("solid", fgColor="DDE7F0")
        head.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[get_column_letter(c)].width = width
    for c in (_letter(YOUR_SCORE), _letter(YOUR_COMMENTS)):
        ws[f"{c}1"].fill = PatternFill("solid", fgColor="F2C200")
        for r in range(2, ws.max_row + 1):
            ws[f"{c}{r}"].fill = yellow
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        # A fixed height (a few lines) keeps long texts from making huge rows; the whole text
        # is still in the cell (click it, or drag the row taller).
        ws.row_dimensions[row[0].row].height = _row_height([c.value for c in row], widths)
    ws.row_dimensions[1].height = 32  # a set height is kept as is (no auto-fit)
    for r in range(1, ws.max_row + 1):  # the score the totals use
        ws[f"{_letter('Final score')}{r}"].font = Font(bold=True)
    last = max(ws.max_row, 2)
    status, agree = _letter("Status"), _letter("Agrees with AI?")
    final, used = _letter("Final score"), _letter("Score used")
    ws.conditional_formatting.add(  # the expert's score is the one that counts: green
        f"{final}2:{used}{last}",
        FormulaRule(formula=[f'${used}2="{EXPERT}"'], fill=PatternFill("solid", fgColor="C6E7C1")),
    )
    ws.conditional_formatting.add(  # rows the AI left: orange status
        f"{status}2:{status}{last}",
        FormulaRule(
            formula=[f'${status}2="Left for a person"'],
            fill=PatternFill("solid", fgColor="FBD5B5"),
        ),
    )
    ws.conditional_formatting.add(
        f"{agree}2:{agree}{last}",
        FormulaRule(formula=[f'${agree}2="No"'], fill=PatternFill("solid", fgColor="F4B6B6")),
    )
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_properties.tabColor = "2E9C5A"  # the sheet to work in
    ws.sheet_view.topLeftCell, ws.sheet_view.selection[0].activeCell = "A1", "A2"
    ws.sheet_view.selection[0].sqref = "A2"
    for other in wb.worksheets:  # open on this sheet alone (no grouped tabs)
        other.sheet_view.tabSelected = other is ws
        if other is not ws and other.title in {q.sheet for q in template.questions.values()}:
            other.sheet_properties.tabColor = "BFBFBF"  # calculation sheets
    wb.active = 0


def link_for_review(path: Path, template: CategoryTemplate, cache_dir: Path) -> None:
    """Bring a scoring workbook up to date for review (e.g. one made before people's scores
    counted in the totals), keeping every row and every person's entry."""
    wb = load_workbook(path)
    _summary_sheet(wb, template, [], question_details(template, cache_dir))
    wb.save(path)


def ai_copy(template: CategoryTemplate, out: Path) -> str:
    """Make sure the AI's copy matches the current scoring workbook. A new copy is made when
    there is none, or when the workbook has changed since (e.g. the experts updated it); the
    AI's earlier answers are carried over for questions and rows that still exist."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_mtime >= template.path.stat().st_mtime:
        return ""
    old = load_workbook(out) if out.exists() else None
    shutil.copyfile(template.path, out)
    if old is None:
        return ""
    wb = load_workbook(out)
    kept = 0
    for name in (REVIEW_SHEET, *OLD_REVIEW_SHEETS):  # people's scores and the AI's notes
        if name in old.sheetnames:
            copy = wb.create_sheet(REVIEW_SHEET, 0)
            for values in old[name].iter_rows(values_only=True):
                copy.append(list(values))
            break
    for sheet in template.questions.values():
        if sheet.sheet not in old.sheetnames:
            continue
        before = old[sheet.sheet]
        heads = {
            str(before.cell(row=sheet.header_row, column=c).value or "").strip(): c
            for c in range(1, before.max_column + 1)
        }
        rows = {
            str(before.cell(row=r, column=1).value or "").strip(): r
            for r in range(sheet.header_row + 1, before.max_row + 1)
        }
        columns = [*sheet.evidence.values(), *(i.column for i in sheet.inputs)]
        if sheet.comments_column:
            columns.append(sheet.comments_column)
        ws = wb[sheet.sheet]
        for label, r in sheet.rows.items():
            if label not in rows:
                continue
            for c in columns:
                head = str(ws.cell(row=sheet.header_row, column=c).value or "").strip()
                value = (
                    before.cell(row=rows[label], column=heads[head]).value
                    if head in heads
                    else None
                )
                if value not in (None, "") and not str(value).startswith("="):
                    ws.cell(row=r, column=c, value=value)
                    kept += 1
    wb.save(out)
    return (
        f"The {out.stem.replace('_ai', '')} scoring workbook has changed since the AI last "
        f"scored, so its copy was rebuilt from the new one; {kept} earlier AI entries were "
        "kept for questions and rows that still exist."
    )


def _number_or_text(value):
    if isinstance(value, (int, float)):
        return value
    try:
        number = float(str(value).rstrip("%"))
        return int(number) if number == int(number) else number
    except ValueError:
        return value


def run_ai_scoring(
    services,
    template: CategoryTemplate,
    scoring_code: str,
    register,
    *,
    codes=None,
    cities=None,
    workers: int | None = None,
    on_progress=None,
) -> AIRunReport:
    """Score the chosen questions for the chosen cities that are ready (Step 2 done), write
    them into the AI copy, then calculate."""
    settings = services.settings
    out = ai_file(settings.scoring_dir, scoring_code)
    note = ai_copy(template, out)
    report = AIRunReport(out)
    tasks, report.cities, report.problems = plan_tasks(template, register, settings, codes, cities)
    if note:
        report.problems.insert(0, note)
    wb = load_workbook(out)
    tasks = [
        t
        for t in tasks
        if _applies(
            wb[template.questions[t.code].sheet],
            template.questions[t.code],
            template.questions[t.code].rows[t.label],
        )
    ]
    ids = bank_ids(settings)
    evidence = {c: load_evidence(phase2_status(settings, c), ids) for c in report.cities}
    for city, found in evidence.items():
        missing = sorted({t.agency for t in tasks if t.city == city} - set(found.parastatals))
        if missing:
            report.problems.append(
                f"{city}: {', '.join(missing)} in the scoring workbook aren't in the city's "
                "Sources workbook, so they have no evidence. Regenerate the scoring workbook "
                "(scripts/make_scoring_skeleton.py) after Step 1 changes the agencies."
            )
    details = question_details(template, settings.scoring_dir / ".cache")
    results: list[ScoredCell] = []
    with keep_awake(), ThreadPoolExecutor(max_workers=workers or settings.max_concurrency) as pool:
        futures = [
            pool.submit(
                score_one,
                services,
                t,
                template.questions[t.code],
                details.get(t.code, {}),
                evidence[t.city],
            )
            for t in tasks
        ]
        for i, future in enumerate(futures, start=1):
            results.append(future.result())
            if on_progress:
                on_progress(i, len(futures))
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    report.log_path = out.parent / "runs" / f"{scoring_code}_{run_id}.jsonl"
    report.log_path.parent.mkdir(parents=True, exist_ok=True)
    with report.log_path.open("w") as log:
        for cell in results:
            sheet = template.questions[cell.task.code]
            ws = wb[sheet.sheet]
            r = sheet.rows[cell.task.label]
            for column in [*sheet.evidence.values(), *(i.column for i in sheet.inputs)]:
                ws.cell(row=r, column=column, value=None)  # replace the previous AI answer
            code = reason_codes.for_kind(cell.kind, cell.detail) if cell.outcome != "scored" else ""
            for column, value in cell.values.items():
                if column == sheet.comments_column:
                    value = reason_codes.tag_comment(value, code)
                ws.cell(row=r, column=column, value=value)
            setattr(report, cell.outcome, getattr(report, cell.outcome) + 1)
            if cell.kind:
                report.reasons[cell.kind] = report.reasons.get(cell.kind, 0) + 1
            if cell.outcome != "scored":
                cell.log["reason_code"] = code
                key = code or reason_codes.FINAL_CHECK
                report.reason_codes[key] = report.reason_codes.get(key, 0) + 1
                if not code:
                    report.problems.append(
                        f"Final check: {cell.task.label} / {cell.task.code} was left blank with no "
                        f"reason recorded ({cell.kind or 'unknown'}). A person should look at it."
                    )
            log.write(json.dumps(cell.log, default=str) + "\n")
    _summary_sheet(wb, template, results, details)
    wb.save(out)
    try:
        recalculate(out, settings.scoring_dir / ".cache")
    except RecalcUnavailable as exc:
        report.problems.append(str(exc))
    write_sidecar(out, settings_version(settings))  # which question bank this file was made with
    if results and not codes:  # a full run; a few questions is a trial, not "scored"
        _mark_scored(settings.scoring_dir, scoring_code, report.cities)
    return report
