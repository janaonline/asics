"""The "Final" scoring files: the AI's draft, with the reviewers' scores where there are some.

For each section (UPD, SC, DPG) this copies the AI scoring workbook (the team's template, already calculated)
to scoring/<year>/final/PARASTATAL_<SECTION>_FINAL.xlsx and, for every reviewed row, types the reviewer's score
into the Points cell. FINAL score = the reviewer's score when there is one, else the draft. The AI workbook
itself is never touched, so the draft and the final stay separate. The file that was there is kept in
final/history/ (AITemplate.save does it), and the workbook is recalculated as Step 3's are.

Each row is labelled in a visible column, the template's Additional Comments, and in a "Final status" sheet:

    Reviewed: Agree / Change / Disagree      the reviewer's decision, with the score that is now final
    Disagree, no score (draft shown)         no Reviewer Score yet: the draft stays, it is NOT a final score
    Change, no score (draft shown)           the same
    Agree, no draft score                    nothing to keep: the row has no score
    Reviewed, score to enter by hand         a calculated question: its points come from Yes/No inputs, so the
                                             reviewer's score cannot be typed; it is listed here and in the sheet
    Draft only                               no reviewer decision: the AI's draft is the score

Nothing here names a city, an agency or a question.
"""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from asics_agent import reviews
from asics_agent.reviews import AGREE_NO_DRAFT
from asics_agent.scoring.template_fill import AITemplate, ai_file_name, ai_path
from asics_agent.scoring.template_import import normalise_code

FINAL_DIR = "final"
LABEL = "FINAL: "
SHEET = "Final status"
DRAFT_ONLY = "Draft only"


def final_path(scoring_dir: Path, scoring_code: str, section: str) -> Path:
    """e.g. scoring/2027/final/PARASTATAL_UPD_FINAL.xlsx"""
    return (
        Path(scoring_dir)
        / FINAL_DIR
        / ai_file_name(scoring_code, section).replace("_AI.xlsx", "_FINAL.xlsx")
    )


@dataclass
class FinalRow:
    city: str
    unit: str
    code: str
    section: str
    status: str  # the label above
    draft: float | None
    final: float | None
    reviewer_score: float | None = None
    comment: str = ""

    @property
    def reviewed(self) -> bool:
        return self.status.startswith("Reviewed")


@dataclass
class FinalReport:
    paths: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    calculated: bool = True
    unchanged: list = field(
        default_factory=list
    )  # files already identical in scores and labels: not rewritten

    def counts(self) -> dict:
        out: dict = {}
        for r in self.rows:
            out[r.status.split(" (")[0]] = out.get(r.status.split(" (")[0], 0) + 1
        return out


def unit_lookup(settings, city_name: str) -> dict:
    """{normalised agency name or short code: short code} from the city's Sources workbook."""
    from asics_agent import review_queue as rq
    from asics_agent.sources_workbook import read_sources_workbook, sources_path, workspace_for

    workspace = workspace_for(settings.outputs_dir, city_name)
    path = sources_path(workspace, city_name)
    if not Path(path).exists():
        return {}
    parastatals, _, _ = read_sources_workbook(path, workspace / "evidence")
    out = {}
    for p in parastatals:
        out[rq._norm(p.id)] = p.id
        out[rq._norm(p.name)] = p.id
    return out


def _draft_scores(path: Path) -> dict:
    """{(code, city casefold, unit casefold): the score the workbook shows} read from the calculated values."""
    from asics_agent.scoring.template_import import read_filled_template

    out = {}
    for row in read_filled_template(path, "AI").rows:
        out[(row.code, row.city.casefold(), row.parastatal.casefold())] = row.score
    return out


def build_final(settings, decisions: list[dict], *, sections=("UPD", "SC", "DPG")) -> FinalReport:
    """Write the Final files from the reviews (`decisions`: reviews.jsonl records or `reviews.read_queue` rows).

    Only decided rows matter; every other row of the AI workbook is labelled "Draft only"."""
    from asics_agent import review_queue as rq

    report = FinalReport()
    by_city: dict[str, dict] = {}
    plan: dict[tuple, dict] = {}  # (section, code, city casefold, unit casefold) -> the decision
    for rec in decisions:
        if not rec.get("decision"):
            continue
        city = str(rec.get("city") or "")
        units = by_city.setdefault(city, unit_lookup(settings, city))
        unit = units.get(rq._norm(rec.get("parastatal")))
        code = normalise_code(rec.get("question"))
        if not unit or not code:
            report.problems.append(
                f"{city} {rec.get('parastatal')} {rec.get('question')}: not matched to a row of the "
                "scoring templates (is the agency in the city's Sources workbook?)."
            )
            continue
        plan[(code.split()[0], code, city.casefold(), unit.casefold())] = rec

    for section in sections:
        source = ai_path(settings.scoring_dir, settings.scoring_code, section)
        if not source.exists():
            continue
        target = final_path(settings.scoring_dir, settings.scoring_code, section)
        target.parent.mkdir(parents=True, exist_ok=True)
        drafts = _draft_scores(source)
        # start again from the AI workbook, so the final never keeps a score of an earlier import
        work = target.parent / f"~{target.name}"
        shutil.copyfile(source, work)
        ai = AITemplate(work, work)
        ai.path = target  # save() keeps the file that was there in final/history/ and writes the new one here
        rows: list[FinalRow] = []
        for code, spec in ai.specs.items():
            for (city_k, unit_k), row_no in ai._row_map(code).items():
                draft = drafts.get((code, city_k, unit_k))
                rec = plan.get((section, code, city_k, unit_k))
                status, final, rscore = DRAFT_ONLY, draft, None
                if rec is not None:
                    d = reviews.decision_label(
                        rec["decision"], rec.get("draft_score"), rec.get("reviewer_score")
                    )
                    rscore = rec.get("reviewer_score")
                    if d.endswith(reviews.NO_SCORE):
                        status = f"{d} (draft shown)"
                    elif d == reviews.AGREE_NO_DRAFT:
                        status = d
                    elif (
                        spec.score_column
                        and not spec.score_is_formula
                        and (rscore not in (None, "") or draft is not None)
                    ):
                        status, final = (
                            f"Reviewed: {d}",
                            float(rscore if rscore not in (None, "") else draft),
                        )
                        written = ai.write(code, row_no, {spec.score_column: final})
                        if written.rejected:
                            status = (
                                "Reviewed, score to enter by hand (not allowed in the Points cell)"
                            )
                            final = draft
                            report.problems += written.rejected
                    elif spec.score_column and not spec.score_is_formula:
                        status = AGREE_NO_DRAFT  # an Agree, but the workbook holds no draft score to keep
                    else:
                        shown = rec["final_score"] if rec.get("final_score") is not None else rscore
                        status = (
                            f"Reviewed, score to enter by hand: {shown:g} (calculated question)"
                        )
                        final = draft
                    note = f"{LABEL}{status}"
                    if rec.get("draft_score") not in (None, ""):
                        note += f"; draft was {float(rec['draft_score']):g}"
                else:
                    note = f"{LABEL}{DRAFT_ONLY}"
                if col := spec.column_for("additional_comments"):
                    ws = ai.wb[spec.sheet]
                    old = str(ws.cell(row_no, col).value or "")
                    ws.cell(row_no, col).value = f"{note} | {old}" if old else note
                    ai.dirty = True
                rows.append(
                    FinalRow(
                        city_k,
                        unit_k,
                        code,
                        section,
                        status,
                        draft,
                        final,
                        rscore,
                        str((rec or {}).get("comment") or ""),
                    )
                )
        if target.exists() and same_as_file(rows, target):
            # nothing new to say: no rewrite and no copy in final/history/
            work.unlink(missing_ok=True)
            report.paths.append(target)
            report.unchanged.append(target)
            report.rows += rows
            continue
        _status_sheet(ai.wb, rows)
        ai.dirty = True
        saved = ai.save(settings.scoring_dir / ".cache", target.parent / "history")
        work.unlink(missing_ok=True)
        _write_record(source, saved.path, len(plan))
        report.calculated &= saved.calculated
        report.problems += saved.problems
        report.paths.append(saved.path)
        report.rows += rows
    return report


def _write_record(ai_file: Path, final_file: Path, reviewed: int) -> None:
    """A record next to the Final file (like the AI file's .ai_info.json): the AI file's own record, which says
    which template and question bank it was made with, plus what the review added. The Scores page reads it for
    its notes; a Final file without one still works (compare_run._info falls back to the AI file's)."""
    from datetime import datetime

    from asics_agent.scoring.template_fill import read_info, write_info

    info = dict(read_info(ai_file))
    info.update(
        {
            "final": True,
            "final_of": ai_file.name,
            "final_built": datetime.now().isoformat(timespec="seconds"),
            "reviewed_rows": reviewed,
        }
    )
    write_info(final_file, info)


def _norm_score(v):
    try:
        return None if v in (None, "") else round(float(v), 4)
    except (TypeError, ValueError):
        return str(v)


def _fingerprint(city, unit, code, status, draft, final, reviewer, comment) -> tuple:
    return (
        str(city).casefold(),
        str(unit).casefold(),
        str(code),
        str(status),
        _norm_score(draft),
        _norm_score(final),
        _norm_score(reviewer),
        str(comment or ""),
    )


def same_as_file(rows: list, path: Path) -> bool:
    """Are the new rows identical, in scores and labels, to the Final status sheet of the file at `path`?"""
    try:
        old = read_final(path)
    except Exception:
        return False
    if not old or len(old) != len(rows):
        return False
    new = sorted(
        _fingerprint(
            r.city, r.unit, r.code, r.status, r.draft, r.final, r.reviewer_score, r.comment
        )
        for r in rows
    )
    then = sorted(
        _fingerprint(
            o.get("City"),
            o.get("Agency"),
            o.get("Question"),
            o.get("Status"),
            o.get("Draft score"),
            o.get("Final score"),
            o.get("Reviewer score"),
            o.get("Reviewer comment"),
        )
        for o in old
    )
    return new == then


def _status_sheet(wb: Workbook, rows: list[FinalRow]) -> None:
    if SHEET in wb.sheetnames:
        del wb[SHEET]
    ws = wb.create_sheet(SHEET)
    ws.append(
        [
            "City",
            "Agency",
            "Question",
            "Status",
            "Draft score",
            "Final score",
            "Reviewer score",
            "Reviewer comment",
        ]
    )
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([r.city, r.unit, r.code, r.status, r.draft, r.final, r.reviewer_score, r.comment])
    ws.append([])
    ws.append(
        [
            "FINAL score = the reviewer's score when there is one, else the AI's draft. 'Draft only' rows have no review."
        ]
    )
    ws.append(
        [
            "'Disagree, no score' and 'Change, no score' rows keep the draft score until a Reviewer Score is entered."
        ]
    )
    ws.column_dimensions["D"].width = 60
    ws.column_dimensions["H"].width = 50


def read_final(path: Path) -> list[dict]:
    """The Final status sheet of a Final file, as dicts (for the Reviews page and the tests)."""
    wb = load_workbook(path, data_only=True)
    if SHEET not in wb.sheetnames:
        return []
    ws = wb[SHEET]
    head = [c.value for c in ws[1]]
    return [
        dict(zip(head, r, strict=False))
        for r in ws.iter_rows(min_row=2, values_only=True)
        if r[0] and r[3]
    ]
