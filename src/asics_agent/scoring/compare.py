"""Human scores against the AI's, one row per (unit, question), for one city.

Human data is read from filled scoring templates (template_import.py). The AI's data is what the
repo already saves: the Step 2 answers workbook (answer, class, confidence, citation) and the
Step 3 AI scoring workbook (`Scores (start here)`, plus the run logs for its inputs). Rows are
matched by city + the unit's short code (BWSSB) + the normalised question code. A parastatal or a
question nobody knows goes to a review list; it is never created or silently dropped.

"Agrees?" is a match within SUM_TOLERANCE (0.02, scoring/tolerance.py): the same rule as the Scores page's
"Same score?" (scoring/scores.py) and the eval report, so DPG 7's 9.99 agrees with 10. Other rules (the same
band, the same source) are shown beside it but are not used to decide agreement.
"""

import collections
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from asics_agent import reason_codes, review_queue, source_requirements
from asics_agent.agents.initial_checks import _SCALE
from asics_agent.models import ALL_PARASTATALS, Question
from asics_agent.parastatal_types import ULG_TYPE, canonical_type, known_type
from asics_agent.scoring.ai import same_question
from asics_agent.scoring.human import SEPARATOR, city_of
from asics_agent.scoring.name_resolution import NOT_IN_REGISTER, split_label
from asics_agent.scoring.template_import import TemplateRead, normalise_code
from asics_agent.scoring.tolerance import SUM_TOLERANCE, close

SAME_SCORE = SUM_TOLERANCE  # as scoring/scores.py ("Same score?"); compare with tolerance.close
MIN_ROWS = 20  # fewer compared rows than this: no percentage (a setting; --min-rows)
ULG_UNIT = "ULG"
REVIEW_SHEET_NAMES = ("Scores (start here)",)
STATUSES = (
    "both",
    "only human",
    "only AI",
    "neither",
    "retired question",
    "question not in this bank version",
    "question changed",
)
_HEAD = PatternFill("solid", fgColor="DDE7F0")


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _key(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _number(value) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(_text(value))
    except ValueError:
        return None


def normalise_url(url: str) -> str:
    """The same page written differently (scheme, www, trailing slash, tracking, #fragment)."""
    text = _text(url)
    if not text:
        return ""
    parts = urlsplit(text if "//" in text else "//" + text)
    query = urlencode(
        sorted((k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_"))
    )
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{host}{path}" + (f"?{query}" if query else "")


def scale_of(methodology: str) -> list[float]:
    """The scores a question's methodology lists (its bands), as the initial checks read them."""
    return sorted({float(n) for n in _SCALE.findall(methodology or "")})


def band_of(score: float | None, scale: list[float]) -> str:
    if score is None or not scale:
        return ""
    near = next((v for v in scale if abs(v - score) < SAME_SCORE), None)
    return f"{near:g}" if near is not None else "between bands"


# -- the AI's side -------------------------------------------------------------------------------
@dataclass
class Step2Row:
    unit: str  # the unit's short code (BWSSB, ULG) or the name found when unknown
    raw_id: str
    question: str = ""
    proposed_score: float | None = None
    answer_class: str = ""
    confidence: str = ""
    rubric_band: str = ""
    citation_url: str = ""
    where_to_find: str = ""
    status: str = ""
    unit_type: str = ""
    known_unit: bool = True
    notes: str = ""  # Step 2's Notes (it says "Missing: <document>" when a 0 was not allowed)
    citation_id: str = ""  # the Citation Sheet row the answer rests on
    blank_reason: str = (
        ""  # why the score is blank (reason_codes); "" in a workbook made before it existed
    )
    what_i_checked: str = ""  # draft mode: what supports the score (draft_mode.what_i_checked)
    review_priority: int | None = None  # draft mode: 1 = check first


@dataclass
class Step3Row:
    ai_score: float | None = None
    your_score: float | None = None
    link: str = ""
    status: str = ""
    inputs: dict = field(default_factory=dict)
    chapter: str = ""
    provision: str = ""
    clause: str = ""
    confidence: str = ""
    question_text: str = ""
    citation_id: str = ""  # the Citation Sheet row the AI relied on
    quote: str = ""  # the passage it quoted
    score_note: str = ""  # why there is no score (e.g. not calculated yet)
    reason: str = ""  # why the AI left the score blank (reason_codes); "" when older or scored
    checked: str = ""  # draft mode: the "What I checked:" line of the Scorer Comments


def read_step2(
    answers: Path, unit_ids: dict[str, str], unit_types: dict[str, str] | None = None
) -> dict[tuple[str, str], Step2Row]:
    """{(unit, raw question id): row} from a Step 2 answers workbook, columns found by header.
    `unit_ids` maps a unit's name or short code (any capitals) to its short code."""
    from asics_agent.workbook import canonical_header, is_scoring_sheet

    wb = load_workbook(answers, read_only=True, data_only=True)
    sheet = next((ws for ws in wb.worksheets if is_scoring_sheet(ws.title)), None)
    out: dict[tuple[str, str], Step2Row] = {}
    if sheet is None:
        return out
    rows = sheet.iter_rows(values_only=True)
    header = [canonical_header(_text(h)) for h in next(rows, ())]
    col = {_key(h): i for i, h in enumerate(header) if h}

    def get(row, name):
        i = col.get(_key(name))
        return "" if i is None or i >= len(row) or row[i] is None else row[i]

    for row in rows:
        name, raw = _text(get(row, "Parastatal")), _text(get(row, "Question ID"))
        if not name or not raw:
            continue
        unit = unit_ids.get(name.casefold())
        out[(unit or name, raw)] = Step2Row(
            unit=unit or name,
            raw_id=raw,
            question=_text(get(row, "Question")),
            proposed_score=_number(get(row, "Proposed Score")),
            answer_class=_text(get(row, "Class")),
            confidence=_text(get(row, "Confidence")),
            rubric_band=_text(get(row, "Rubric Band")),
            citation_url=_text(get(row, "Citation URL")),
            where_to_find=_text(get(row, "Where to Find It")),
            status=_text(get(row, "Status")),
            unit_type=_text(get(row, "Parastatal Type")),
            known_unit=unit is not None,
            notes=_text(get(row, "Notes")),
            citation_id=_text(get(row, "Citation ID")),
            blank_reason=_text(get(row, "Blank Reason")),
            what_i_checked=_text(get(row, "What I Checked")),
            review_priority=(
                int(p) if (p := _number(get(row, "Review Priority"))) is not None else None
            ),
        )
    return out


def read_step3(
    ai_workbook: Path, runs_dir: Path | None, scoring_code: str
) -> dict[tuple[str, str], Step3Row]:
    """{(normalised code, row label): row} from the AI scoring workbook's review sheet (found by
    header text), with each row's inputs from the latest run log that scored it."""
    out: dict[tuple[str, str], Step3Row] = {}
    if ai_workbook is None or not Path(ai_workbook).exists():
        return out
    wb = load_workbook(ai_workbook, read_only=True, data_only=True)
    ws = next((wb[n] for n in REVIEW_SHEET_NAMES if n in wb.sheetnames), None)
    if ws is not None:
        rows = ws.iter_rows(values_only=True)
        header = [_key(h) for h in next(rows, ())]
        col = {h: i for i, h in enumerate(header) if h}

        def get(row, name):
            i = col.get(_key(name))
            return "" if i is None or i >= len(row) or row[i] is None else row[i]

        for row in rows:
            code = _text(get(row, "Question"))
            label = _text(get(row, "Row"))
            norm = normalise_code(code)
            if not norm or not label:
                continue
            out[(norm, label)] = Step3Row(
                ai_score=_number(get(row, "AI score")),
                your_score=_number(get(row, "★ Your score")),
                link=_text(get(row, "Link")),
                status=_text(get(row, "Status")),
                question_text=_text(get(row, "Question text")),
            )
    latest: dict[tuple[str, str], dict] = {}
    for path in sorted(Path(runs_dir).glob(f"{scoring_code}_*.jsonl")) if runs_dir else []:
        try:
            lines = path.read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            norm = normalise_code(rec.get("code", ""))
            if not norm or not rec.get("row"):
                continue
            key = (norm, _text(rec["row"]))
            if key not in latest or _text(rec.get("at")) >= _text(latest[key].get("at")):
                latest[key] = rec
    for key, rec in latest.items():
        row = out.setdefault(key, Step3Row())
        row.inputs = rec.get("inputs") or {}
        row.chapter, row.provision = _text(rec.get("chapter")), _text(rec.get("provision"))
        row.clause, row.confidence = _text(rec.get("clause")), _text(rec.get("confidence"))
        row.reason = _text(rec.get("reason_code"))
        if not row.link:
            row.link = _text(rec.get("link"))
    return out


# -- the comparison ------------------------------------------------------------------------------
@dataclass
class Unit:
    id: str  # short code, e.g. BWSSB, or ULG
    name: str = ""
    type: str = ""  # a type code, or ULG_TYPE


@dataclass
class CityInputs:
    city: str  # the register's name
    aliases: list[str]  # other names the files may use (Bangalore)
    units: dict[str, Unit]  # short code -> unit (the register and the Sources workbook)
    bank: dict[str, Question]  # the current bank, by normalised code
    retired: dict[str, Question] = field(default_factory=dict)  # codes of earlier banks
    raw_to_code: dict[str, str] = field(default_factory=dict)  # a bank's own id -> normalised
    old_raw_to_code: dict[str, str] = field(default_factory=dict)  # same, for earlier banks
    # code -> what changed between the last earlier bank and the one in use (bank_status.changed_fields)
    changed: dict[str, list[str]] = field(default_factory=dict)
    # which sides of the comparison hold work made with an earlier bank: "human", "step2", "step3"
    stale_sides: set = field(default_factory=set)
    # side -> what changed since the bank THAT side was made with (when it is archived); else `changed`
    side_changes: dict = field(default_factory=dict)
    step2: dict[tuple[str, str], Step2Row] = field(default_factory=dict)
    step3: dict[tuple[str, str], Step3Row] = field(default_factory=dict)
    ulg: bool = False  # the ULG category: one unit per city, labelled by the bare city name
    bank_version: str = ""
    modes: str = ""  # "Step 2: draft; Step 3: draft; setting now: draft" (run_info.modes_text)
    notes: list[str] = field(default_factory=list)
    unregistered: set = field(default_factory=set)  # unit codes the register lacks
    city_in_register: bool = True
    # For the "AI zeros" sheet: the Citation Sheet as it is now (Parastatal only)
    parastatals: dict = field(default_factory=dict)  # unit id -> Parastatal
    citations: list = field(default_factory=list)  # every Citation Sheet row, usable or not
    rule: object = None  # the Law/Policy cut-off rule


@dataclass
class CompareRow:
    city: str
    unit: str
    unit_type: str
    code: str
    section: str
    status: str
    question: str = ""
    max_score: float | None = None
    human_score: float | None = None
    ai_score: float | None = None
    ai_score_from: str = ""
    difference: float | None = None
    agrees: str = ""
    human_band: str = ""
    ai_band: str = ""
    same_band: str = ""
    human_inputs: str = ""
    ai_inputs: str = ""
    inputs_in_common: str = ""
    human_source: str = ""
    human_location: str = ""
    ai_citation_url: str = ""
    ai_where_to_find: str = ""
    ai_step3_link: str = ""
    ai_citation_id: str = ""
    ai_quote: str = ""
    same_source: str = ""
    ai_class: str = ""
    ai_confidence: str = ""
    ai_rubric_band: str = ""
    scorer: str = ""
    human_file: str = ""
    human_comments: str = ""
    # Human 0, AI blank because a required source is missing: "candidate 0: missing <document>"
    candidate_zero: str = ""
    # Where the AI's evidence came from: "Human-verified" when the rows it cited include a row a
    # person marked Human-Verified?, else "App-found". And whether the agency had a usable
    # human-verified row tagged for the question (so coverage can be read fairly: a row the AI left
    # blank cites nothing, so its origin is always "App-found").
    source_origin: str = ""
    hv_available: str = ""
    # When the AI wrote a 0 (ai_score == 0): how it got there and what the required-source gate says
    zero_route: str = ""  # Step 2 ZERO-CHECKED | Step 3 typed | Step 3 calculated | Step 2 proposal
    zero_gate: str = ""  # allowed | blocked by the scan | required source missing | ...
    zero_documents: str = ""  # each required document and whether it was present
    zero_copy_types: str = (
        ""  # how each of those documents was obtained (plain HTTP, archived, ...)
    )
    zero_scan: str = ""  # the scan's result
    ai_blank_reason: str = ""  # the AI's score is blank: why (reason_codes), or the final check
    # Draft mode: the confidence level the draft carries (High | Medium | Needs confirmation), what supports
    # it, and how urgently a person should check it (1 = first); all blank in a strict-mode run
    ai_level: str = ""
    ai_checked: str = ""
    ai_priority: int | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Comparison:
    city: str
    rows: list[CompareRow] = field(default_factory=list)
    review: list[tuple[str, str]] = field(default_factory=list)  # (what, why)
    notes: list[str] = field(default_factory=list)
    bank_version: str = ""
    modes: str = ""
    files: list[str] = field(default_factory=list)
    ai_source: str = ""  # "draft" or "final": which AI scoring files the AI side was read from


def _inputs_text(values: dict) -> str:
    return "; ".join(f"{k}: {v}" for k, v in values.items() if v not in (None, ""))


def _inputs_overlap(human: dict, ai: dict) -> str:
    h = {_key(k): v for k, v in human.items() if v not in (None, "")}
    a = {_key(k): v for k, v in (ai or {}).items() if v not in (None, "")}
    common = set(h) & set(a)
    if not common:
        return "no inputs with the same name" if h and a else ""
    same = sum(1 for k in common if _text(h[k]).casefold() == _text(a[k]).casefold())
    return f"{same} same, {len(common) - same} different"


def _label(unit: str, city: str, ulg: bool) -> str:
    return city if ulg else f"{city}{SEPARATOR}{unit}"


def code_for_raw(raw: str, info: CityInputs) -> tuple[str | None, bool]:
    """(normalised code, found in the current bank) for the id a Step 2 file uses."""
    from asics_agent.bank_status import BankContext

    return BankContext(
        info.bank, info.retired, info.raw_to_code, info.old_raw_to_code
    ).code_for_raw(raw)


def _draft_fields(row: "CompareRow", s2, s3) -> None:
    """Draft mode: the level, what was checked and the priority of the AI's draft. The Step 3 reading counts
    when the score is Step 3's; the level is the lower of the two when both have one."""
    from asics_agent import draft_eval, draft_mode

    l2 = draft_eval.level_of(s2.confidence) if s2 and s2.what_i_checked else ""
    l3 = draft_eval.level_of(s3.confidence) if s3 and s3.checked else ""
    from_step3 = row.ai_score_from == "Step 3" and l3
    level = draft_mode.tighter(l2, l3) if from_step3 and l2 else (l3 if from_step3 else l2)
    if not level:
        return
    row.ai_level = level
    row.ai_checked = (s3.checked if from_step3 else (s2.what_i_checked if s2 else "")) or (
        s2.what_i_checked if s2 else ""
    )
    row.ai_priority = (
        s2.review_priority if s2 and s2.review_priority and not from_step3 else None
    ) or draft_mode.priority(level, row.ai_score, _basis(row.ai_checked))


def _basis(checked: str) -> str:
    m = re.search(r"Basis: (.*?)(?: \| |$)", checked or "")
    return m.group(1) if m else ""


def _zero_route(row: "CompareRow", s2, s3) -> str:
    """How the AI's 0 was written: by the gate in Step 2 (ZERO-CHECKED), as a typed score in Step 3,
    as a score the template calculated from the inputs in Step 3, or as a quote-backed 0 in Step 2."""
    if s2 is not None and source_requirements.ZERO_CHECKED in s2.notes:
        return "Step 2 ZERO-CHECKED"
    if row.ai_score_from == "Step 3":
        return "Step 3 calculated" if s3 is not None and s3.inputs else "Step 3 typed"
    return "Step 2 proposal (a 0 backed by a quote)"


_CITED = re.compile(r"[A-Z][A-Z0-9]*-\d+")
_ALSO = re.compile(
    r"(?:ALSO|Other sources used):\s*(.+?)(?=\s*(?:CONFIRM:|SCORE-BLANK:|RTI-TARGET:|SCALE-MISMATCH|"
    r"Reviewer to capture)|$)",
    re.S,
)


def _origin(row: "CompareRow", s2, s3, info: "CityInputs") -> None:
    """Fill source_origin and hv_available from the Citation Sheet's Human-Verified? column."""
    row.source_origin = "App-found"
    flagged = {c.citation_id: c for c in info.citations if c.human_verified}
    if not flagged:
        row.hv_available = "No"
        return
    cited = {s2.citation_id if s2 is not None else "", s3.citation_id if s3 is not None else ""}
    for found in _ALSO.findall(s2.notes if s2 is not None else ""):
        cited |= set(_CITED.findall(found))
    if cited & set(flagged):
        row.source_origin = "Human-verified"
    code = source_requirements.code_key(row.code)
    row.hv_available = (
        "Yes"
        if any(
            c.parastatal_id in (row.unit, ALL_PARASTATALS)
            and code in {source_requirements.code_key(q) for q in c.question_ids}
            and source_requirements._usable(c)
            for c in flagged.values()
        )
        else "No"
    )


def _audit_zero(row: "CompareRow", s2, s3, info: "CityInputs") -> None:
    """Fill the zero_* fields of a row where the AI wrote a 0, from the Citation Sheet as it is now."""
    row.zero_route = _zero_route(row, s2, s3)
    question = info.bank.get(row.code)
    if question is not None and question.is_rollup:
        row.zero_gate = "roll-up question: the sum of its parts, which are listed on their own rows"
        return
    parastatal = info.parastatals.get(row.unit)
    if parastatal is None or not info.citations:
        row.zero_gate = "not checked: no Citation Sheet for this unit (or the rule is off)"
        return
    rows = [c for c in info.citations if c.parastatal_id in (row.unit, ALL_PARASTATALS)]
    audit = source_requirements.audit_zero(
        source_requirements.required_for(row.code), parastatal, rows, rule=info.rule
    )
    row.zero_gate, row.zero_documents, row.zero_scan = (
        audit["gate"],
        audit["documents"],
        audit["scan"],
    )
    row.zero_copy_types = audit.get("copies", "")


def compare_city(info: CityInputs, templates: list[TemplateRead]) -> Comparison:
    """Compare the human rows of `templates` for `info.city` with the AI's saved results."""
    out = Comparison(
        info.city, bank_version=info.bank_version, modes=info.modes, notes=list(info.notes)
    )
    names = {n.casefold() for n in [info.city, *info.aliases]}
    unit_lookup = {u.id.casefold(): u for u in info.units.values()}
    unit_lookup.update({u.name.casefold(): u for u in info.units.values() if u.name})
    ulg_names = {n.casefold() for n in [info.city, *info.aliases, ULG_UNIT.casefold()]}

    # (unit id, code) -> sources
    human: dict[tuple[str, str], object] = {}
    template_text: dict[str, str] = {}
    for t in templates:
        out.files.append(t.path.name)
        unclassified = [  # sheets skipped by their name (Instructions...) are expected
            f"Sheet {s}: {why}" for s, why in t.report.sheets_skipped if "by its name" not in why
        ]
        for line in t.report.problems + unclassified:
            out.review.append((f"{t.path.name}", line))
        for sheet, row, why in t.report.rows_skipped:
            out.review.append((f"{t.path.name} / {sheet} row {row}", f"row skipped: {why}"))
        for row in t.rows:
            if _text(row.city).casefold() not in names:
                continue
            unit = unit_lookup.get(row.parastatal.casefold())
            if info.ulg and row.parastatal.casefold() in ulg_names:
                unit = unit_lookup.get(ULG_UNIT.casefold()) or Unit(ULG_UNIT, info.city, ULG_TYPE)
            if unit is None:
                out.review.append(
                    (
                        f"{t.path.name} / {row.sheet} row {row.row}",
                        f"The parastatal {row.parastatal} ({row.city}) is not a known unit of "
                        f"{info.city}, so it was not matched with the AI's. Add it to the city "
                        "register or fix its short code in the template.",
                    )
                )
                unit = Unit(row.parastatal, row.parastatal, canonical_type(row.parastatal_type))
            human[(unit.id, row.code)] = row
            template_text[row.code] = (
                t.questions.get(row.code).text if row.code in t.questions else ""
            )

    ai_keys: dict[tuple[str, str], tuple[Step2Row | None, Step3Row | None]] = {}
    for (unit_name, raw), s2 in info.step2.items():
        code, _ = code_for_raw(raw, info)
        if code is None:
            out.review.append(
                (f"Step 2 answer {unit_name} / {raw}", "The question id is not a code we can read.")
            )
            continue
        if not s2.known_unit:
            out.review.append(
                (
                    f"Step 2 answer {unit_name} / {raw}",
                    f"The Step 2 file names {unit_name}, which is not a known unit of {info.city}.",
                )
            )
        ai_keys[(s2.unit, code)] = (s2, ai_keys.get((s2.unit, code), (None, None))[1])
    for (code, label), s3 in info.step3.items():
        if _text(city_of(label)).casefold() not in names:
            continue
        who = split_label(label)[1] or ULG_UNIT
        unit = unit_lookup.get(who.casefold())
        if unit is None and not info.ulg:
            out.review.append(
                (f"AI score {label} / {code}", f"{who} is not a known unit of {info.city}.")
            )
        unit_id = unit.id if unit else who
        ai_keys[(unit_id, code)] = (ai_keys.get((unit_id, code), (None, None))[0], s3)

    for key in sorted(set(human) | set(ai_keys)):
        unit_id, code = key
        h = human.get(key)
        s2, s3 = ai_keys.get(key, (None, None))
        unit = info.units.get(unit_id) or unit_lookup.get(unit_id.casefold())
        unit_type = (unit.type if unit else "") or (
            canonical_type(h.parastatal_type) if h and known_type(h.parastatal_type) else ""
        )
        if not unit_type and s2 and s2.unit_type:
            unit_type = canonical_type(s2.unit_type) if known_type(s2.unit_type) else ""
        q = info.bank.get(code)
        row = CompareRow(
            city=info.city,
            unit=unit_id,
            unit_type=unit_type or "unknown",
            code=code,
            section=code.split(" ")[0],
            status="",
            question=q.text if q else "",
            max_score=q.max_score if q else (h.max_score if h else None),
            scorer=h.scorer if h else "",
            human_file=h.file if h else "",
        )
        if unit is None:
            row.notes.append("not matched to a known unit")
        if unit_id in info.unregistered or not info.city_in_register:
            row.notes.append(NOT_IN_REGISTER)
        if q is None:
            archived = info.retired.get(code)
            row.status = "retired question" if archived else "question not in this bank version"
            row.question = archived.text if archived else (template_text.get(code, "") or "")
            row.notes.append(
                "this question is in an earlier question bank but not the current one"
                if archived
                else "the current question bank has no such code"
            )
        scale = scale_of(q.methodology) if q else []
        if h:
            row.human_score = h.score
            if h.score_note:
                row.notes.append(f"human: {h.score_note}")
            row.human_inputs = _inputs_text({**h.inputs, **h.calculated})
            row.human_source = h.source_link
            row.human_location = "; ".join(
                f"{label} {value}"
                for label, value in (
                    ("chapter", h.chapter),
                    ("provision", h.provision),
                    ("clause", h.clause),
                    ("page", h.page),
                )
                if value
            )
            row.human_comments = h.comments
            row.human_band = band_of(h.score, scale)
        if s2:
            row.ai_class, row.ai_confidence = s2.answer_class, s2.confidence
            row.ai_rubric_band = s2.rubric_band
            row.ai_citation_url, row.ai_where_to_find = s2.citation_url, s2.where_to_find
        if s3:
            row.ai_step3_link = s3.link
            row.ai_citation_id, row.ai_quote = s3.citation_id, s3.quote
            if s3.score_note:
                row.notes.append(f"AI: {s3.score_note}")
            row.ai_confidence = row.ai_confidence or s3.confidence
            row.ai_inputs = _inputs_text(s3.inputs)
            if s3.ai_score is not None:
                row.ai_score, row.ai_score_from = s3.ai_score, "Step 3"
        if row.ai_score is None and s2 and s2.proposed_score is not None:
            row.ai_score, row.ai_score_from = s2.proposed_score, "Step 2 proposal"
        if row.ai_score is None and (s2 or s3):
            row.ai_blank_reason = (
                (s3.reason if s3 else "")
                or (s2.blank_reason if s2 else "")
                or reason_codes.FINAL_CHECK
            )
        _draft_fields(row, s2, s3)
        row.ai_band = band_of(row.ai_score, scale)
        row.inputs_in_common = _inputs_overlap(
            {**(h.inputs if h else {}), **(h.calculated if h else {})}, s3.inputs if s3 else {}
        )
        urls = [normalise_url(u) for u in (row.ai_citation_url, row.ai_step3_link) if u]
        if row.human_source and urls:
            row.same_source = "Yes" if normalise_url(row.human_source) in urls else "No"

        # did the human and the AI answer the question the bank now asks?
        if q is not None:
            changed = []
            if (h_text := template_text.get(code, "")) and not same_question(h_text, q.text):
                changed.append("the scoring template asks a different question from the bank")
            if s2 and s2.question and not same_question(s2.question, q.text):
                changed.append("Step 2 answered a different question under this code")
            if s3 and s3.question_text and not same_question(s3.question_text, q.text):
                changed.append("Step 3 scored a different question under this code")
            # the question was edited in the current bank: a score made under the earlier wording or
            # methodology is not comparable with one made under the new
            old_work, what = [], []
            for label, key, present in (
                ("People's", "human", h),
                ("Step 2's", "step2", s2),
                ("Step 3's", "step3", s3),
            ):
                if present is None or key not in info.stale_sides:
                    continue
                fields = info.side_changes.get(key, info.changed).get(code)
                if fields:
                    old_work.append(label)
                    what += [f for f in fields if f not in what]
            if old_work:
                changed.append(
                    f"the question changed in the current bank ({', '.join(what)}) "
                    f"and {' and '.join(old_work)} score was made with the earlier question bank"
                )
            row.notes += changed
        if row.status == "":
            has_human, has_ai = row.human_score is not None, row.ai_score is not None
            if changed_text := [
                n
                for n in row.notes
                if "different question" in n or "question changed in the current bank" in n
            ]:
                row.status = "question changed"
                row.notes.append("not compared: " + "; ".join(changed_text))
            elif has_human and has_ai:
                row.status = "both"
            elif has_human:
                row.status = "only human"
            elif has_ai:
                row.status = "only AI"
            else:
                row.status = "neither"
        if row.status == "only human" and row.human_score == 0 and s2:
            # The AI left it blank because the sources the question requires were not all in the
            # Citation Sheet: say which, so the team can add them and run Step 1 again
            if m := re.search(r"Missing: (.+?)\.(?:\s|$)", s2.notes):
                row.candidate_zero = f"candidate 0: missing {m.group(1).strip()}"
                row.notes.append(row.candidate_zero)
        _origin(row, s2, s3, info)
        if row.ai_score == 0:
            _audit_zero(row, s2, s3, info)
        if row.status == "both":
            row.difference = round(row.ai_score - row.human_score, 6)
            row.agrees = "Yes" if close(row.ai_score, row.human_score) else "No"
            row.same_band = (
                ("Yes" if row.human_band == row.ai_band else "No")
                if row.human_band and row.ai_band
                else ""
            )
        out.rows.append(row)
    out.rows.sort(key=lambda r: (r.unit, r.code))
    return out


# -- the summary ---------------------------------------------------------------------------------
def _split_code(code: str):
    m = re.match(r"([A-Za-z]+)\s*(\d+)\s*([a-z]?)", code)
    return (m.group(1), int(m.group(2)), m.group(3)) if m else (code, 0, "")


def coverage(rows: list[CompareRow]) -> tuple[int, int]:
    """(rows a person scored, how many of those the AI scored too). This is how much of the
    work the AI reaches; it says nothing about whether it scored the same."""
    human = [r for r in rows if r.status in ("both", "only human")]
    return len(human), sum(r.status == "both" for r in human)


def coverage_text(rows: list[CompareRow]) -> str:
    human, both = coverage(rows)
    return f"{both} of {human} ({100 * both / human:.0f}%)" if human else "no human-scored rows"


def agreement_text(rows: list[CompareRow], min_rows: int = MIN_ROWS) -> str:
    """How often the AI and people gave the same score, where BOTH scored. Kept apart from
    coverage: a high agreement on a few rows says little, and low coverage says nothing about
    agreement."""
    both = [r for r in rows if r.status == "both"]
    agree = sum(r.agrees == "Yes" for r in both)
    if not both:
        return "no row is scored by both"
    if len(both) < min_rows:
        return f"{agree} of {len(both)} agree (a percentage shows from {min_rows} compared rows)"
    return f"{agree} of {len(both)} ({100 * agree / len(both):.0f}%)"


def summarise(rows: list[CompareRow], key, min_rows: int) -> list[list]:
    """[group, human scored, coverage, compared, agree, % agree, only human, only AI]: coverage
    (AI scored of human scored) and agreement (when both scored) are separate columns; the
    agreement % shows only from min_rows."""
    groups: dict[str, list[CompareRow]] = {}
    for r in rows:
        groups.setdefault(key(r) or "(blank)", []).append(r)
    out = []
    for name in sorted(groups):
        both = [r for r in groups[name] if r.status == "both"]
        agree = sum(r.agrees == "Yes" for r in both)
        pct = (
            f"{100 * agree / len(both):.0f}%"
            if len(both) >= min_rows
            else f"not shown (fewer than {min_rows} compared)"
        )
        out.append(
            [
                name,
                coverage(groups[name])[0],
                coverage_text(groups[name]),
                len(both),
                agree,
                pct,
                sum(r.status == "only human" for r in groups[name]),
                sum(r.status == "only AI" for r in groups[name]),
            ]
        )
    return out


COLUMNS = [
    ("City", "city"),
    ("Unit", "unit"),
    ("Unit type", "unit_type"),
    ("Section", "section"),
    ("Question", "code"),
    ("Status", "status"),
    ("Question text (bank)", "question"),
    ("Max score", "max_score"),
    ("Human score", "human_score"),
    ("AI score", "ai_score"),
    ("AI score from", "ai_score_from"),
    ("Difference (AI − human)", "difference"),
    ("Agrees? (within 0.02)", "agrees"),
    ("Human band", "human_band"),
    ("AI band", "ai_band"),
    ("Same band?", "same_band"),
    ("Human inputs", "human_inputs"),
    ("AI inputs", "ai_inputs"),
    ("Inputs in common", "inputs_in_common"),
    ("Human source link", "human_source"),
    ("Human chapter / provision / clause / page", "human_location"),
    ("AI citation URL (Step 2)", "ai_citation_url"),
    ("AI where to find it (Step 2)", "ai_where_to_find"),
    ("AI link (Step 3)", "ai_step3_link"),
    ("AI citation ID", "ai_citation_id"),
    ("AI quote", "ai_quote"),
    ("Same source?", "same_source"),
    ("AI class", "ai_class"),
    ("AI confidence", "ai_confidence"),
    ("AI rubric band (Step 2)", "ai_rubric_band"),
    ("Scorer", "scorer"),
    ("Human file", "human_file"),
    ("Human comments", "human_comments"),
    ("AI blank: reason", "ai_blank_reason"),
    ("Candidate 0 (AI blank: a required source is missing)", "candidate_zero"),
    ("Source origin", "source_origin"),
    ("Human-verified source available?", "hv_available"),
    ("Notes", "notes"),
]


ORIGIN_EXTRA = ["AI zeros", "False zeros (AI 0, human above 0)"]


def summarise_with_zeros(rows: list[CompareRow], key, min_rows: int) -> list[list]:
    """summarise(), plus for each group how many zeros the AI wrote and how many were false zeros
    (AI 0, a person gave points)."""
    groups: dict[str, list[CompareRow]] = {}
    for r in rows:
        groups.setdefault(key(r) or "(blank)", []).append(r)
    out = []
    for line in summarise(rows, key, min_rows):
        mine = groups[line[0]]
        zeros = [r for r in mine if r.ai_score == 0]
        false = [r for r in zeros if r.human_score is not None and r.human_score > 0]
        out.append([*line, len(zeros), len(false)])
    return out


ZERO_COLUMNS = [
    "City",
    "Parastatal",
    "Question",
    "Question text",
    "Route",
    "Gate result (today)",
    "Required documents (present or not)",
    "Copy types that supported the zero",
    "Scan result",
    "AI score from",
    "Human score",
    "Agree?",
    "False zero? (AI 0, human above 0)",
    "Source origin",
    "Human-verified source available?",
]


def write_comparison(
    comp: Comparison, path: Path, min_rows: int = MIN_ROWS, extra: dict | None = None
) -> Path:
    """`extra`: the consolidated tables ({source: {view: Table}}), added as sheets so Excel users
    get the same views as the Scores page."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([f"{comp.city}: human scores compared with the AI's"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(
        [
            "Files",
            "; ".join(comp.files) or "none",
        ]
    )
    ws.append(["Question bank", comp.bank_version or "unknown"])
    ws.append(["Mode", comp.modes or "unknown"])
    if comp.ai_source:
        ws.append(
            [
                "AI side",
                "FINAL scores: reviewed rows use the reviewer's score, the others are the AI's draft "
                "(scoring/<year>/final)"
                if comp.ai_source == "final"
                else "DRAFT scores: the AI's own (scoring/<year>/ai)",
            ]
        )
    ws.append(
        [
            "Agrees?",
            "A match of the human score and the AI score within 0.02 (the same rule as the Scores "
            f"page and the eval report). Percentages show only from {min_rows} compared rows (setting).",
        ]
    )
    by_status = {s: sum(r.status == s for r in comp.rows) for s in STATUSES}
    ws.append([])
    ws.append(["Rows by status", "Rows"])
    for s, n in by_status.items():
        ws.append([s, n])
    ws.append(
        [
            "Coverage (AI scored of human scored)",
            coverage_text(comp.rows),
            "Of the rows a person scored, how many the AI scored too. It says nothing about "
            "whether the scores are the same.",
        ]
    )
    ws.append(
        [
            "Agreement when both scored",
            agreement_text(comp.rows, min_rows),
            "Of the rows scored by both, how many have the same score.",
        ]
    )
    candidates = [r for r in comp.rows if r.candidate_zero]
    ws.append(
        [
            "Candidate 0 (human 0, AI blank, a required source is missing)",
            len(candidates),
            "A person scored 0 and the AI left the score blank because the sources the question "
            "requires were not all in the Citation Sheet. Add them and run Step 1 and Step 2 again.",
        ]
    )
    zeros = [r for r in comp.rows if r.ai_score == 0]
    false_zeros = [r for r in zeros if r.human_score is not None and r.human_score > 0]
    ws.append(
        [
            "AI zeros (rows where the AI wrote a 0)",
            len(zeros),
            "Listed on the AI zeros sheet, with the route each took and what the required-source "
            "gate says.",
        ]
    )
    for route in sorted({r.zero_route for r in zeros}):
        ws.append([f"   {route}", sum(r.zero_route == route for r in zeros)])
    ws.append(
        [
            "False zeros (AI 0, human above 0)",
            len(false_zeros),
            "The AI wrote a 0 where a person gave points: the costly mistake to watch.",
        ]
    )
    ws.append(
        [
            "AI 0 and human 0",
            sum(r.human_score == 0 for r in zeros),
            "The AI and a person both gave 0.",
        ]
    )
    ws.append(
        [
            "AI 0, no human score",
            sum(r.human_score is None for r in zeros),
            "Nothing to compare the AI's 0 with.",
        ]
    )
    for document, n in sorted(
        {
            d: sum(r.candidate_zero == d for r in candidates)
            for d in {r.candidate_zero for r in candidates}
        }.items(),
        key=lambda item: -item[1],
    ):
        ws.append([f"   {document}", n])
    header = [
        "",
        "Human scored",
        "Coverage (AI scored of them)",
        "Compared (both scored)",
        "Agree",
        "% agree",
        "Only human",
        "Only AI",
    ]
    for title, key in (
        ("By section", lambda r: r.section),
        ("By AI class", lambda r: r.ai_class or "(no AI class)"),
        ("By parastatal type", lambda r: r.unit_type),
    ):
        ws.append([])
        ws.append([title, *header[1:]])
        for cell in ws[ws.max_row]:
            cell.font, cell.fill = Font(bold=True), _HEAD
        for line in summarise(comp.rows, key, min_rows):
            ws.append(line)
    # Coverage, agreement and zeros for each source origin: the AI's evidence from a source a person
    # verified against one the app found, and where a human-verified source was available or not
    for title, key in (
        ("By source origin (the rows the AI cited)", lambda r: r.source_origin or "App-found"),
        (
            "By human-verified source available for the question",
            lambda r: f"Available: {r.hv_available or 'No'}",
        ),
    ):
        ws.append([])
        ws.append([title, *header[1:], *ORIGIN_EXTRA])
        for cell in ws[ws.max_row]:
            cell.font, cell.fill = Font(bold=True), _HEAD
        for line in summarise_with_zeros(comp.rows, key, min_rows):
            ws.append(line)
    both = sorted(
        (r for r in comp.rows if r.status == "both" and r.agrees == "No"),
        key=lambda r: -abs(r.difference or 0),
    )
    ws.append([])
    ws.append(["Biggest disagreements first", "Unit", "Human", "AI", "Difference", "AI class"])
    for cell in ws[ws.max_row]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    for r in both[:25]:
        ws.append([r.code, r.unit, r.human_score, r.ai_score, r.difference, r.ai_class])
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 26
    for c in "CDEF":
        ws.column_dimensions[c].width = 18

    zero_sheet = wb.create_sheet("AI zeros", 1)
    zero_sheet.append(ZERO_COLUMNS)
    for cell in zero_sheet[1]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    for r in sorted(
        zeros,
        key=lambda r: (
            r not in false_zeros,  # false zeros first
            r.unit,
            _split_code(r.code),
        ),
    ):
        agree = (
            "no human score"
            if r.human_score is None
            else "Yes"
            if r.human_score == 0
            else "No: false zero"
        )
        zero_sheet.append(
            [
                comp.city,
                r.unit,
                r.code,
                r.question,
                r.zero_route,
                r.zero_gate,
                r.zero_documents,
                r.zero_copy_types,
                r.zero_scan,
                r.ai_score_from,
                r.human_score,
                agree,
                "Yes" if r in false_zeros else "",
                r.source_origin,
                r.hv_available,
            ]
        )
    for i, width in enumerate(
        (14, 12, 10, 50, 26, 26, 70, 40, 70, 16, 12, 16, 12, 16, 16), start=1
    ):
        zero_sheet.column_dimensions[get_column_letter(i)].width = width
    zero_sheet.freeze_panes = "D2"
    for row in zero_sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    cmp = wb.create_sheet("Compare")
    cmp.append([name for name, _ in COLUMNS])
    for cell in cmp[1]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    for r in sorted(comp.rows, key=lambda r: (r.unit, _split_code(r.code))):
        cmp.append(
            ["; ".join(r.notes) if attr == "notes" else getattr(r, attr) for _, attr in COLUMNS]
        )
    for i, (name, _) in enumerate(COLUMNS, start=1):
        cmp.column_dimensions[get_column_letter(i)].width = (
            60
            if "text" in name
            or name
            in (
                "Human inputs",
                "AI inputs",
                "Notes",
            )
            else 18
        )
    cmp.freeze_panes = "G2"
    for row in cmp.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    for source, views in (extra or {}).items():
        for name, table in views.items():
            if not table:
                continue
            sheet = wb.create_sheet(f"{source} - {name}"[:31])
            sheet.append(table.headers)
            for cell in sheet[1]:
                cell.font, cell.fill = Font(bold=True), _HEAD
            for row in table.rows:
                sheet.append(row)
            sheet.freeze_panes = sheet.cell(row=2, column=min(4, len(table.headers)))
            sheet.column_dimensions["A"].width = 18
    attention = wb.create_sheet("Needs Attention", 1)
    attention.append(["Why the AI left the score blank", "Rows"])
    for cell in attention[1]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    blanks = [r for r in comp.rows if r.ai_blank_reason]
    counts = collections.Counter(r.ai_blank_reason for r in blanks)
    for code in (*reason_codes.REASON_CODES, reason_codes.FINAL_CHECK):
        if counts.get(code):
            attention.append([code, counts[code]])
    if not blanks:
        attention.append(["Nothing: no blank AI score on a row with an AI answer.", 0])
    attention.append([])
    attention.append(["Unit", "Question", "Reason", "Human score", "Status"])
    for cell in attention[attention.max_row]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    for r in sorted(blanks, key=lambda r: (r.ai_blank_reason, r.unit, _split_code(r.code))):
        attention.append([r.unit, r.code, r.ai_blank_reason, r.human_score, r.status])
    attention.column_dimensions["A"].width = 46
    attention.column_dimensions["B"].width = 12
    attention.column_dimensions["C"].width = 46
    queue = review_queue.from_compare(comp.rows, comp.city)
    if any(r.ai_level for r in comp.rows):  # a draft-mode run: the Review Queue sheet
        review_queue.write_sheet(wb, queue, index=2, kept=review_queue.decisions_in(path))
    rev = wb.create_sheet("Review list")
    rev.append(["Where", "What needs a look"])
    for cell in rev[1]:
        cell.font, cell.fill = Font(bold=True), _HEAD
    for where, why in comp.review:
        rev.append([where, why])
    for n in comp.notes:
        rev.append(["Note", n])
    rev.column_dimensions["A"].width = 50
    rev.column_dimensions["B"].width = 120
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# -- the AI's side read from the AI's copies of the templates ----------------------------------
_CITATION = re.compile(r"Citation\s+(\S+?):")
_QUOTE = re.compile(r'Quote:\s*"(.*?)"\s*(?:\n|$)', re.S)
_CONFIDENCE = re.compile(r"AI \((\w+) confidence\)")
_CHECKED = re.compile(r"What I checked: (.*)")
_CONFIDENCE_DRAFT = re.compile(r"AI \(confidence: ([\w ]+?)\)")  # draft mode: "AI (confidence: Needs confirmation)"


def step3_from_templates(reads: list[TemplateRead]) -> dict[tuple[str, str], Step3Row]:
    """{(normalised code, row label): row} from AI-filled templates, read with the same reader as
    the human ones. The label is "City – Parastatal" (just the city for a ULG template)."""
    out: dict[tuple[str, str], Step3Row] = {}
    for read in reads:
        for row in read.rows:
            label = f"{row.city}{SEPARATOR}{row.parastatal}" if row.parastatal else row.city
            quote = _QUOTE.search(row.comments)
            cid = _CITATION.search(row.additional_comments)
            conf = _CONFIDENCE.search(row.comments) or _CONFIDENCE_DRAFT.search(row.comments)
            out[(row.code, label)] = Step3Row(
                ai_score=row.score,
                link=row.source_link,
                inputs={**row.inputs, **row.calculated},
                chapter=row.chapter,
                provision=row.provision,
                clause=row.clause,
                confidence=conf.group(1).strip().capitalize() if conf else "",
                question_text=read.questions[row.code].text if row.code in read.questions else "",
                citation_id=cid.group(1) if cid else "",
                quote=quote.group(1) if quote else "",
                score_note=row.score_note,
                reason=reason_codes.parse_tag(row.comments),
                checked=m.group(1).strip() if (m := _CHECKED.search(row.comments)) else "",
            )
    return out
