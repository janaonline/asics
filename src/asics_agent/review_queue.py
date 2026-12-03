"""The Review Queue: the rows of a draft-mode result that a person should check, and what they decided.

One sheet, "Review Queue", in the Step 2 answers workbook and in the Compare workbook:

  * a row for every draft with confidence "Needs confirmation" and every Medium zero (High rows are not queued);
  * sorted by Review priority, 1 = check first: partial-evidence drafts first, drafted zeros last so they can be
    confirmed in bulk (priorities are in draft_mode.priority);
  * the draft score, why it is not higher, exactly what to check (pages, documents, search terms) and what the
    model checked, and three columns for the person: Reviewer Decision (Agree, Change, Disagree), Reviewer Score
    and Reviewer Comment.

Decisions are read back with `read_decisions` and saved with `append_reviews` into one JSONL file under
outputs/ (`reviews_path`). Each line is one decision with the FINAL score (the draft score for Agree, the
Reviewer Score otherwise). scripts/eval_report.py reads that file as golden data. A re-run keeps a decision
whose draft score is unchanged. Nothing here names a city or a question.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from asics_agent import draft_mode

SHEET = "Review Queue"
DECISIONS = ("Agree", "Change", "Disagree")
COLUMNS = [
    ("Review Priority", 9),
    ("City", 14),
    ("Parastatal", 16),
    ("Question ID", 11),
    ("Question", 45),
    ("Draft Score", 9),
    ("Max Score", 9),
    ("Confidence", 18),
    ("Why not higher", 45),
    ("What to check", 55),
    ("What I Checked", 60),
    ("Reviewer Decision", 16),
    ("Reviewer Score", 10),
    ("Reviewer Comment", 40),
]
_HEADER = PatternFill("solid", fgColor="DDE7F0")
PRIORITY_HELP = [
    ("1", "Check first: a partial-evidence draft, or no draft score."),
    (
        "2",
        "A zero where relevant text was found or a required source did not open, or a Medium positive score.",
    ),
    ("3", "A zero with only a missing document or an incomplete crawl: confirm in bulk."),
    ("4", "A Medium zero: confirm in bulk, last."),
]


@dataclass
class QueueRow:
    priority: int
    city: str
    parastatal: str  # the unit's short code
    code: str  # the question id as the bank writes it
    question: str
    draft: float | None
    max_score: float | None
    confidence: str
    why: str
    to_check: str
    checked: str
    parastatal_name: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (_norm(self.parastatal_name or self.parastatal), _norm(self.code))


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def sort_key(row: QueueRow):
    return (row.priority, row.parastatal, _code_order(row.code))


def _code_order(code: str):
    m = re.match(r"([A-Za-z]+)[\s\-]*(\d+)([a-z]*)", str(code or ""))
    return (m.group(1), int(m.group(2)), m.group(3)) if m else (str(code), 0, "")


def from_answers(answers, questions: dict, parastatals, city: str) -> list[QueueRow]:
    """Queue rows from Step 2's answers (draft mode): Needs confirmation rows and Medium zeros."""
    names = {p.id: p.name for p in parastatals}
    rows = []
    for a in answers:
        if not a.confidence or a.review_priority is None:
            continue
        if not draft_mode.in_review_queue(a.confidence, a.proposed_score):
            continue
        q = questions.get(a.question_id)
        rows.append(
            QueueRow(
                priority=int(a.review_priority),
                city=city,
                parastatal=a.parastatal_id,
                parastatal_name=names.get(a.parastatal_id, a.parastatal_id),
                code=q.raw_id if q else a.question_id,
                question=q.text if q else "",
                draft=a.proposed_score,
                max_score=q.max_score if q else None,
                confidence=a.confidence,
                why=a.review_reason,
                to_check=a.to_check,
                checked=a.what_i_checked,
            )
        )
    return sorted(rows, key=sort_key)


def _part(checked: str, label: str) -> str:
    m = re.search(rf"{label}: (.*?)(?: \| |$)", checked or "")
    return m.group(1).strip() if m else ""


def from_compare(compare_rows, city: str) -> list[QueueRow]:
    """Queue rows from the Compare workbook's rows (draft-mode runs only: a row without a confidence level is
    a strict-mode row and is not queued). The draft score is the AI's (Step 3, else Step 2's proposal)."""
    rows = []
    for r in compare_rows:
        if not r.ai_level:
            continue
        queued = draft_mode.in_review_queue(r.ai_level, r.ai_score) or (
            r.ai_level == draft_mode.NEEDS and r.ai_score is None
        )
        if not queued:
            continue
        checked = r.ai_checked
        terms = re.search(r"index search for \u201c(.*?)\u201d", checked or "")
        why = _part(checked, "Basis")
        rows.append(
            QueueRow(
                priority=int(
                    r.ai_priority or draft_mode.priority(r.ai_level, r.ai_score, why) or 1
                ),
                city=city,
                parastatal=r.unit,
                parastatal_name=r.unit,
                code=r.code,
                question=r.question,
                draft=r.ai_score,
                max_score=r.max_score,
                confidence=r.ai_level,
                why=why,
                to_check=draft_mode.to_check(
                    urls=[u for u in (r.ai_citation_url, r.ai_step3_link) if u][:1],
                    terms=terms.group(1) if terms else "",
                    missing=[m.strip() for m in _part(checked, "Missing").split(", ") if m.strip()],
                    unreadable=[
                        m.strip() for m in _part(checked, "Did not open").split(", ") if m.strip()
                    ],
                    where=r.ai_where_to_find,
                ),
                checked=checked,
            )
        )
    return sorted(rows, key=sort_key)


# -- the sheet -----------------------------------------------------------------------------------------------
def _existing_decisions(wb) -> dict:
    """{(unit, code): (draft, decision, score, comment)} typed into a previous Review Queue sheet."""
    ws = next((w for w in wb.worksheets if w.title == SHEET), None)
    if ws is None:
        return {}
    head = {str(c.value or "").strip(): i for i, c in enumerate(ws[1])}
    out = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        unit, code = r[head["Parastatal"]], r[head["Question ID"]]
        decision, score, comment = (
            r[head["Reviewer Decision"]],
            r[head["Reviewer Score"]],
            r[head["Reviewer Comment"]],
        )
        if unit and code and (decision or score is not None or comment):
            out[(_norm(unit), _norm(code))] = (r[head["Draft Score"]], decision, score, comment)
    return out


def decisions_in(path) -> dict:
    """The decisions typed into the Review Queue sheet of the workbook at `path` ({} when there is none)."""
    from openpyxl import load_workbook

    try:
        if not Path(path).exists():
            return {}
        return _existing_decisions(load_workbook(path, data_only=True))
    except Exception:
        return {}


def write_sheet(
    wb: Workbook, rows: list[QueueRow], *, index: int = 2, kept: dict | None = None
) -> None:
    """Write (replace) the Review Queue sheet; decisions already typed there (in this workbook, or in `kept`,
    read from the file about to be overwritten) are kept when the draft score is unchanged."""
    kept = {**_existing_decisions(wb), **(kept or {})}
    if (old := next((w for w in wb.worksheets if w.title == SHEET), None)) is not None:
        wb.remove(old)
    ws = wb.create_sheet(SHEET, min(index, len(wb.worksheets)))
    for i, (name, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=i, value=name)
        cell.font, cell.fill = Font(bold=True), _HEADER
        ws.column_dimensions[cell.column_letter].width = width
    ws.freeze_panes = "A2"
    wrap = Alignment(wrap_text=True, vertical="top")
    for q in sorted(rows, key=sort_key):
        old = kept.get(q.key)
        same = old is not None and _same_score(old[0], q.draft)
        ws.append(
            [
                q.priority,
                q.city,
                q.parastatal_name or q.parastatal,
                q.code,
                q.question,
                q.draft,
                q.max_score,
                q.confidence,
                q.why,
                q.to_check,
                q.checked,
                old[1] if same else None,
                old[2] if same else None,
                old[3] if same else None,
            ]
        )
        for cell in ws[ws.max_row]:
            cell.alignment = wrap
    if not rows:
        ws.append(
            ["", "", "", "", "Nothing needs confirmation.", "", "", "", "", "", "", "", "", ""]
        )
    last = max(ws.max_row, 2)
    validation = DataValidation(type="list", formula1=f'"{",".join(DECISIONS)}"', allow_blank=True)
    validation.prompt, validation.promptTitle = "Choose one: " + ", ".join(DECISIONS), "Decision"
    ws.add_data_validation(validation)
    validation.add(f"L2:L{last}")
    # the plain-words guide, under the table
    ws.append([])
    ws.append(["", "", "", "", "What the confidence labels mean", ""])
    for line in draft_mode.HELP_LINES:
        ws.append(["", "", "", "", line])
    ws.append(["", "", "", "", "Review priority (1 = check first)"])
    for n, text in PRIORITY_HELP:
        ws.append(["", "", "", "", f"{n}: {text}"])
    ws.append(
        [
            "",
            "",
            "",
            "",
            "Reviewer Decision: Agree keeps the draft score; Change or Disagree uses your Reviewer Score.",
        ]
    )


def _same_score(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return a in (None, "") and b in (None, "")


# -- decisions -> the reviews file ---------------------------------------------------------------------------
def reviews_path(outputs_root) -> Path:
    return Path(outputs_root) / "reviews" / "reviews.jsonl"


def final_score(decision: str, draft, reviewer_score):
    """The score after review: the draft for Agree; the reviewer's score for Change or Disagree (None when
    the reviewer gave none: the decision is then not usable as golden data)."""
    d = (decision or "").strip().lower()
    if d == "agree":
        return None if draft in (None, "") else float(draft)
    if d in ("change", "disagree") and reviewer_score not in (None, ""):
        return float(reviewer_score)
    return None


def read_decisions(workbook_path: Path, *, category: str = "") -> list[dict]:
    """Every decided row of a workbook's Review Queue sheet, as a JSON-ready dict."""
    from openpyxl import load_workbook

    wb = load_workbook(workbook_path, data_only=True, read_only=False)
    ws = next((w for w in wb.worksheets if w.title == SHEET), None)
    if ws is None:
        return []
    head = {str(c.value or "").strip(): i for i, c in enumerate(ws[1])}
    out = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        decision = str(r[head["Reviewer Decision"]] or "").strip().title()
        if decision not in DECISIONS:
            continue
        draft = r[head["Draft Score"]]
        score = r[head["Reviewer Score"]]
        out.append(
            {
                "category": category,
                "city": r[head["City"]],
                "parastatal": r[head["Parastatal"]],
                "question": r[head["Question ID"]],
                "confidence": r[head["Confidence"]],
                "draft_score": draft,
                "decision": decision,
                "reviewer_score": score,
                "final_score": final_score(decision, draft, score),
                "comment": r[head["Reviewer Comment"]],
                "source": workbook_path.name,
                "at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    return out


def _identity(rec: dict) -> tuple:
    return (
        _norm(rec.get("city")),
        _norm(rec.get("parastatal")),
        _norm(rec.get("question")),
        rec.get("draft_score"),
        rec.get("decision"),
        rec.get("reviewer_score"),
        rec.get("comment") or "",
    )


def append_reviews(path: Path, records: list[dict]) -> int:
    """Append decisions to the JSONL file; a decision already there (same row, draft, decision, score and
    comment) is not added twice. Returns the number written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = {_identity(r) for r in load_records(path)}
    new = [r for r in records if _identity(r) not in seen]
    with path.open("a", encoding="utf-8") as handle:
        for r in new:
            handle.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    return len(new)


def load_records(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def golden(path: Path) -> dict:
    """{(city, unit, question): the latest decision with a final score}: the reviewed rows as golden data."""
    out = {}
    for rec in load_records(path):
        if rec.get("final_score") is None:
            continue
        out[(_norm(rec.get("city")), _norm(rec.get("parastatal")), _norm(rec.get("question")))] = (
            rec
        )
    return out
