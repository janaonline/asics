"""Reviews: read a reviewed Review Queue workbook, summarise it, and import the decisions.

Used by the portal's Reviews page and by scripts/import_reviews.py, so both save the same way:

  * `read_queue` reads EVERY row of the Review Queue sheet (decided or not);
  * `summarize` counts Agree / Change / Disagree, rows with no decision, decisions with no score, and the rows
    whose draft score has changed since the reviewer saw it (the current Step 2 answers differ);
  * `import_decisions` keeps ONE decision per city, agency and question (the latest wins), so importing the same
    workbook twice adds nothing, and keeps the earlier reviews file in outputs/reviews/history/.

A decision of Disagree or Change with no Reviewer Score is not a final score: it is labelled "Disagree, no score"
(or "Change, no score"), the draft stays visible, and it is left out of the Final file's scores until a score is
entered. An Agree on a row with no draft score is "Agree, no draft score": nothing to keep either.

Nothing here names a city, an agency or a question.
"""

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from asics_agent import review_queue as rq

NO_SCORE = "no score"
AGREE_NO_DRAFT = "Agree, no draft score"


def decision_label(decision: str, draft, reviewer_score) -> str:
    """The label a decision carries: "Agree", "Change", "Disagree", or the no-score variants."""
    d = (decision or "").strip().title()
    if d not in rq.DECISIONS:
        return ""
    if d == "Agree":
        return d if draft not in (None, "") else AGREE_NO_DRAFT
    return d if reviewer_score not in (None, "") else f"{d}, {NO_SCORE}"


def _key(city, parastatal, question) -> tuple[str, str, str]:
    return (rq._norm(city), rq._norm(parastatal), rq._norm(question))


def record_key(rec: dict) -> tuple[str, str, str]:
    return _key(rec.get("city"), rec.get("parastatal"), rec.get("question"))


# -- reading ---------------------------------------------------------------------------------------------------
def read_queue(path: Path) -> list[dict]:
    """Every row of the workbook's Review Queue sheet: the draft, and the decision if there is one."""
    wb = load_workbook(path, data_only=True)
    ws = next((w for w in wb.worksheets if w.title == rq.SHEET), None)
    if ws is None:
        return []
    head = {str(c.value or "").strip(): i for i, c in enumerate(ws[1])}
    need = (
        "City",
        "Parastatal",
        "Question ID",
        "Draft Score",
        "Reviewer Decision",
        "Reviewer Score",
    )
    if any(n not in head for n in need):
        return []
    out = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not (r[head["Parastatal"]] and r[head["Question ID"]]):
            continue  # the help lines under the table
        decision = str(r[head["Reviewer Decision"]] or "").strip().title()
        decision = decision if decision in rq.DECISIONS else ""
        draft, score = r[head["Draft Score"]], r[head["Reviewer Score"]]
        out.append(
            {
                "city": r[head["City"]],
                "parastatal": r[head["Parastatal"]],
                "question": r[head["Question ID"]],
                "confidence": r[head.get("Confidence", 0)] if "Confidence" in head else "",
                "draft_score": draft,
                "decision": decision,
                "reviewer_score": score,
                "comment": r[head["Reviewer Comment"]] if "Reviewer Comment" in head else "",
                "label": decision_label(decision, draft, score),
                "final_score": rq.final_score(decision, draft, score),
            }
        )
    return out


def current_drafts(answers_workbook: Path) -> dict:
    """{(city-free) (agency, question): Proposed Score} from a Step 2 answers workbook's scoring sheet, to see
    which drafts changed since a reviewer decided. The key is (normalised agency name, normalised question)."""
    from asics_agent.workbook import canonical_header, is_scoring_sheet

    wb = load_workbook(answers_workbook, read_only=True, data_only=True)
    sheet = next((w for w in wb.worksheets if is_scoring_sheet(w.title)), None)
    if sheet is None:
        return {}
    rows = sheet.iter_rows(values_only=True)
    head = [canonical_header(str(h or "")) for h in next(rows, ())]
    col = {h: i for i, h in enumerate(head)}
    if not {"Parastatal", "Question ID", "Proposed Score"} <= set(col):
        return {}
    return {
        (rq._norm(r[col["Parastatal"]]), rq._norm(r[col["Question ID"]])): r[col["Proposed Score"]]
        for r in rows
        if r[col["Parastatal"]]
    }


def _same(a, b) -> bool:
    return rq._same_score(a, b)


# -- the summary -----------------------------------------------------------------------------------------------
@dataclass
class Summary:
    rows: int = 0
    agree: int = 0
    change: int = 0
    disagree: int = 0
    no_decision: int = 0
    no_score: list = field(
        default_factory=list
    )  # decided Change or Disagree without a Reviewer Score
    changed_since_draft: list = field(
        default_factory=list
    )  # (agency, question, draft seen, draft now)
    by_label: dict = field(default_factory=dict)

    @property
    def decided(self) -> int:
        return self.agree + self.change + self.disagree

    @property
    def importable(self) -> int:
        return self.decided


def summarize(queue: list[dict], current: dict | None = None) -> Summary:
    """Counts for the Reviews page. `current` is `current_drafts` of the city's latest Step 2 answers (optional)."""
    s = Summary(rows=len(queue))
    for r in queue:
        s.by_label[r["label"] or "no decision"] = s.by_label.get(r["label"] or "no decision", 0) + 1
        if not r["decision"]:
            s.no_decision += 1
            continue
        s.agree += r["decision"] == "Agree"
        s.change += r["decision"] == "Change"
        s.disagree += r["decision"] == "Disagree"
        if r["decision"] != "Agree" and r["reviewer_score"] in (None, ""):
            s.no_score.append(r)
        if current is not None:
            now = current.get((rq._norm(r["parastatal"]), rq._norm(r["question"])), "missing")
            if now != "missing" and not _same(r["draft_score"], now):
                s.changed_since_draft.append(
                    (r["parastatal"], r["question"], r["draft_score"], now)
                )
    return s


# -- the import ------------------------------------------------------------------------------------------------
@dataclass
class ImportResult:
    path: Path
    added: int = 0  # decisions that are new
    replaced: int = 0  # an earlier decision for the same row, now the latest
    unchanged: int = 0  # already there exactly as imported
    history: Path | None = None
    total: int = 0


def _record(row: dict, *, category: str, source: str, at: str) -> dict:
    return {
        "category": category,
        "city": row["city"],
        "parastatal": row["parastatal"],
        "question": row["question"],
        "confidence": row.get("confidence"),
        "draft_score": row["draft_score"],
        "decision": row["decision"],
        "reviewer_score": row["reviewer_score"],
        "final_score": row["final_score"],
        "label": row["label"],
        "comment": row.get("comment"),
        "source": source,
        "at": at,
    }


def _same_decision(a: dict, b: dict) -> bool:
    return (
        a.get("decision") == b.get("decision")
        and _same(a.get("draft_score"), b.get("draft_score"))
        and _same(a.get("reviewer_score"), b.get("reviewer_score"))
        and (a.get("comment") or "") == (b.get("comment") or "")
    )


def import_decisions(
    outputs_root, queue: list[dict], *, category: str = "", source: str = ""
) -> ImportResult:
    """Save the decided rows of `queue` into outputs/reviews/reviews.jsonl: one line per city, agency and question
    (the latest decision wins). The file as it was is copied to outputs/reviews/history/ first when anything
    changes. Importing the same workbook twice changes nothing."""
    path = rq.reviews_path(outputs_root)
    existing = {record_key(r): r for r in rq.load_records(path)}
    result = ImportResult(path)
    at = datetime.now().isoformat(timespec="seconds")
    merged = dict(existing)
    for row in queue:
        if not row["decision"]:
            continue
        new = _record(row, category=category, source=source, at=at)
        key = record_key(new)
        if key in existing and _same_decision(existing[key], new):
            result.unchanged += 1
            continue
        result.replaced += key in existing
        result.added += key not in existing
        merged[key] = new
    result.total = len(merged)
    if result.added or result.replaced:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            history = path.parent / "history"
            history.mkdir(parents=True, exist_ok=True)
            result.history = history / f"reviews_{datetime.now():%Y%m%d-%H%M%S}.jsonl"
            shutil.copyfile(path, result.history)
        with path.open("w", encoding="utf-8") as handle:
            for rec in merged.values():
                handle.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return result
