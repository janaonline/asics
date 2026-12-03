"""Reviews: reading a reviewed Review Queue, the summary, the import (one decision per row, the earlier file kept)
and the Final scoring files. Fixtures only: nothing under outputs/ is touched."""

import dataclasses
import json
import shutil

import pytest
from openpyxl import Workbook, load_workbook

from asics_agent import draft_mode as dm
from asics_agent import review_queue as rq
from asics_agent import reviews
from asics_agent.categories import category_settings
from asics_agent.scoring import final as final_scoring
from asics_agent.scoring.recalc import soffice
from asics_agent.scoring.template_import import read_structures
from tests.test_human_submissions import CITY, UNIT, _template

needs_calc = pytest.mark.skipif(soffice() is None, reason="LibreOffice is not installed")


def _qrow(code, draft, priority=1, city="Sample City", agency="Sample Board"):
    return rq.QueueRow(
        priority=priority,
        city=city,
        parastatal=agency,
        parastatal_name=agency,
        code=code,
        question="Is it there?",
        draft=draft,
        max_score=5.0,
        confidence=dm.NEEDS,
        why="why",
        to_check="Open: x",
        checked="Basis: x",
    )


def _workbook(path, decisions):
    """A Step 2-like workbook whose Review Queue holds three rows; `decisions` = {row: (decision, score, comment)}."""
    wb = Workbook()
    wb.active.title = "Scoring - Sample City"
    rq.write_sheet(
        wb,
        [_qrow("UPD 1a", 2.5), _qrow("UPD 1b", 0.0, 3), _qrow("UPD 2", None), _qrow("UPD 3", 1.0)],
    )
    ws = wb[rq.SHEET]
    for r in range(2, ws.max_row + 1):
        code = ws.cell(r, 4).value
        if code in decisions:
            d, score, comment = decisions[code]
            ws.cell(r, 12).value, ws.cell(r, 13).value, ws.cell(r, 14).value = d, score, comment
    wb.save(path)
    return path


DECISIONS = {
    "UPD 1a": ("Change", 5.0, "the Act says so"),
    "UPD 1b": ("Agree", None, ""),
    "UPD 2": ("Disagree", None, "no source"),  # no Reviewer Score
}


@pytest.fixture
def book(tmp_path):
    return _workbook(tmp_path / "Reviewed.xlsx", DECISIONS)


# -- labels, reading, summary --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "decision, draft, score, label",
    [
        ("Agree", 2.5, None, "Agree"),
        ("Agree", None, None, "Agree, no draft score"),
        ("Change", 2.5, 5, "Change"),
        ("Change", 2.5, None, "Change, no score"),
        ("Disagree", 0, 2.5, "Disagree"),
        ("disagree", 0, None, "Disagree, no score"),
        ("", 2.5, 5, ""),
        ("Maybe", 2.5, 5, ""),
    ],
)
def test_the_label_says_when_a_decision_has_no_score(decision, draft, score, label):
    assert reviews.decision_label(decision, draft, score) == label


def test_every_row_of_the_queue_is_read_decided_or_not(book):
    queue = reviews.read_queue(book)
    by = {r["question"]: r for r in queue}
    assert by["UPD 1a"]["final_score"] == 5.0 and by["UPD 1b"]["final_score"] == 0.0
    assert by["UPD 2"]["final_score"] is None and by["UPD 2"]["draft_score"] is None
    assert by["UPD 3"]["decision"] == "" and by["UPD 3"]["label"] == ""
    assert len(queue) == 4  # the help lines under the table are not rows


def test_the_summary_counts_decisions_rows_without_a_decision_or_a_score_and_changed_drafts(book):
    queue = reviews.read_queue(book)
    current = {
        (rq._norm("Sample Board"), rq._norm("UPD 1a")): 3.75,
        (rq._norm("Sample Board"), rq._norm("UPD 1b")): 0.0,
    }
    s = reviews.summarize(queue, current)
    assert (s.rows, s.agree, s.change, s.disagree, s.no_decision) == (4, 1, 1, 1, 1)
    assert [r["question"] for r in s.no_score] == ["UPD 2"]
    assert [(c[1], c[2], c[3]) for c in s.changed_since_draft] == [
        ("UPD 1a", 2.5, 3.75)
    ]  # 1b is unchanged
    assert s.decided == 3 and s.importable == 3
    assert reviews.summarize(queue).changed_since_draft == []  # no current answers to compare with


def test_a_workbook_without_a_review_queue_or_with_other_headers_reads_as_nothing(tmp_path):
    wb = Workbook()
    wb.active.title = "Other"
    path = tmp_path / "x.xlsx"
    wb.save(path)
    assert reviews.read_queue(path) == []


# -- the import ----------------------------------------------------------------------------------------------
def test_importing_the_same_workbook_twice_adds_nothing(book, tmp_path):
    root = tmp_path / "outputs"
    queue = reviews.read_queue(book)
    first = reviews.import_decisions(root, queue, category="parastatal", source=book.name)
    assert (first.added, first.replaced, first.unchanged, first.total) == (3, 0, 0, 3)
    assert first.history is None  # there was no earlier file
    path = rq.reviews_path(root)
    before = path.read_text()
    second = reviews.import_decisions(root, queue, category="parastatal", source=book.name)
    assert (second.added, second.replaced, second.unchanged) == (0, 0, 3)
    assert (
        path.read_text() == before and second.history is None
    )  # nothing changed: no history copy either
    assert len(path.read_text().splitlines()) == 3


def test_the_latest_decision_per_city_agency_and_question_is_kept_and_the_earlier_file_too(
    book, tmp_path
):
    root = tmp_path / "outputs"
    reviews.import_decisions(root, reviews.read_queue(book), category="parastatal", source="a.xlsx")
    path = rq.reviews_path(root)
    earlier = path.read_text()
    second = _workbook(
        tmp_path / "Reviewed2.xlsx", {**DECISIONS, "UPD 2": ("Change", 1.0, "found it")}
    )
    result = reviews.import_decisions(
        root, reviews.read_queue(second), category="parastatal", source="b.xlsx"
    )
    assert (result.added, result.replaced, result.unchanged) == (0, 1, 2)
    records = [json.loads(x) for x in path.read_text().splitlines()]
    assert len(records) == 3  # one per row, never two
    upd2 = next(r for r in records if r["question"] == "UPD 2")
    assert (upd2["decision"], upd2["final_score"], upd2["source"]) == ("Change", 1.0, "b.xlsx")
    assert result.history is not None and result.history.parent.name == "history"
    assert result.history.read_text() == earlier  # the earlier version is kept
    # the same workbook as the first one again: its UPD 2 decision replaces the later one (latest import wins)
    again = reviews.import_decisions(
        root, reviews.read_queue(book), category="parastatal", source="a.xlsx"
    )
    assert again.replaced == 1 and len(path.read_text().splitlines()) == 3


def test_disagree_with_no_score_is_saved_with_the_draft_visible_but_is_not_a_final_score(tmp_path):
    root = tmp_path / "outputs"
    book = _workbook(
        tmp_path / "r.xlsx", {"UPD 1a": ("Disagree", None, "wrong"), "UPD 3": ("Agree", None, "")}
    )
    reviews.import_decisions(root, reviews.read_queue(book), category="parastatal", source="r.xlsx")
    records = {r["question"]: r for r in rq.load_records(rq.reviews_path(root))}
    assert records["UPD 1a"]["label"] == "Disagree, no score"
    assert records["UPD 1a"]["draft_score"] == 2.5 and records["UPD 1a"]["final_score"] is None
    gold = rq.golden(rq.reviews_path(root))
    assert [k[2] for k in gold] == [
        rq._norm("UPD 3")
    ]  # only the decision with a final score is golden data


def test_undecided_rows_are_not_imported(tmp_path):
    root = tmp_path / "outputs"
    book = _workbook(tmp_path / "r.xlsx", {})
    result = reviews.import_decisions(
        root, reviews.read_queue(book), category="parastatal", source="r.xlsx"
    )
    assert result.total == 0 and not rq.reviews_path(root).exists()


def test_the_script_and_the_page_use_the_same_import(tmp_path):
    import importlib.util

    from asics_agent.config import PROJECT_ROOT

    spec = importlib.util.spec_from_file_location(
        "import_reviews", PROJECT_ROOT / "scripts" / "import_reviews.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.reviews is reviews  # one code path


# -- the Final files -----------------------------------------------------------------------------------------
@pytest.fixture
def settings(practice, tmp_path):
    folder, base, _ = practice
    vs = category_settings(base, "parastatal")
    outputs = vs.outputs_dir / "practice"
    vs = dataclasses.replace(
        vs,
        outputs_dir=outputs,
        outputs_root=tmp_path / "outputs",
        city_register=outputs / "practice_register.xlsx",
        scoring_dir=tmp_path / "scoring",
    )
    for ai in folder.glob("ai/PARASTATAL_*_AI*"):
        target = vs.scoring_dir / "ai" / ai.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ai, target)
    return vs


def _typed_codes(settings, section, n):
    specs = read_structures(load_workbook(_template(section)))
    return [c for c, s in specs.items() if s.max_score and not s.score_is_formula][:n]


@needs_calc
def test_the_final_file_takes_the_reviewers_score_and_keeps_the_draft_elsewhere(settings, tmp_path):
    section = "UPD"
    codes = _typed_codes(settings, section, 3)
    third = {
        "city": CITY,
        "parastatal": UNIT,
        "question": codes[2],
        "draft_score": None,
        "decision": "Agree",
        "reviewer_score": None,
        "final_score": None,
        "comment": "",
    }
    ai_file = settings.scoring_dir / "ai" / f"PARASTATAL_{section}_AI.xlsx"
    before = ai_file.read_bytes()
    decisions = [
        {
            "city": CITY,
            "parastatal": UNIT,
            "question": codes[0],
            "draft_score": 0.0,
            "decision": "Change",
            "reviewer_score": 2.5,
            "final_score": 2.5,
            "comment": "c",
        },
        {
            "city": CITY,
            "parastatal": UNIT,
            "question": codes[1],
            "draft_score": None,
            "decision": "Disagree",
            "reviewer_score": None,
            "final_score": None,
            "comment": "no score",
        },
    ]
    report = final_scoring.build_final(settings, [*decisions, third], sections=(section,))
    assert not report.problems or all("LibreOffice" in p for p in report.problems), report.problems
    path = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, section)
    assert (
        report.paths == [path]
        and path.name == f"PARASTATAL_{section}_FINAL.xlsx"
        and path.parent.name == "final"
    )
    assert ai_file.read_bytes() == before  # draft and final stay separate
    rows = {(r["Question"], r["Agency"]): r for r in final_scoring.read_final(path)}
    first, second = rows[(codes[0], UNIT.casefold())], rows[(codes[1], UNIT.casefold())]
    assert (
        first["Status"] == "Reviewed: Change"
        and first["Final score"] == 2.5
        and first["Reviewer score"] == 2.5
    )
    assert (
        second["Status"].startswith("Disagree, no score")
        and second["Final score"] == second["Draft score"]
    )
    agree = rows[
        (codes[2], UNIT.casefold())
    ]  # an Agree on a row with no draft score: nothing to keep
    assert agree["Status"] in ("Agree, no draft score", "Reviewed: Agree")
    other = [r for (q, a), r in rows.items() if q not in codes[:3] and a == UNIT.casefold()]
    assert other and all(r["Status"] == "Draft only" for r in other)
    # the score cell and the visible label
    wb = load_workbook(path)
    spec = read_structures(wb)[codes[0]]
    row = next(
        r
        for r in range(spec.first_row, spec.last_row + 1)
        if str(wb[spec.sheet].cell(r, spec.column_for("parastatal")).value).casefold()
        == UNIT.casefold()
    )
    assert wb[spec.sheet].cell(row, spec.score_column).value in (
        2.5,
        "=" + str(2.5),
    )  # typed into the Points cell
    label = wb[spec.sheet].cell(row, spec.column_for("additional_comments")).value
    assert label.startswith("FINAL: Reviewed: Change") and "draft was 0" in label


@needs_calc
def test_a_second_build_keeps_the_earlier_final_file_and_starts_again_from_the_draft(settings):
    section = "UPD"
    code = _typed_codes(settings, section, 1)[0]
    one = [
        {
            "city": CITY,
            "parastatal": UNIT,
            "question": code,
            "draft_score": 0.0,
            "decision": "Change",
            "reviewer_score": 2.5,
            "final_score": 2.5,
            "comment": "",
        }
    ]
    final_scoring.build_final(settings, one, sections=(section,))
    path = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, section)
    final_scoring.build_final(
        settings, [], sections=(section,)
    )  # no decisions now: everything is draft only
    assert list(
        (path.parent / "history").glob("PARASTATAL_UPD_FINAL_*.xlsx")
    )  # the earlier file is kept
    rows = final_scoring.read_final(path)
    assert rows and all(
        r["Status"] == "Draft only" for r in rows
    )  # no score of the earlier import is left


def test_a_decision_for_an_agency_that_is_not_in_the_sources_workbook_is_reported(settings):
    bad = [
        {
            "city": CITY,
            "parastatal": "Nowhere Board",
            "question": "UPD 1a",
            "draft_score": 1,
            "decision": "Agree",
            "reviewer_score": None,
            "final_score": 1.0,
        }
    ]
    report = final_scoring.build_final(settings, bad, sections=())
    assert report.problems and "not matched" in report.problems[0]


@needs_calc
def test_a_calculated_question_cannot_take_a_typed_score_and_says_so(settings):
    from asics_agent.scoring.template_fill import AITemplate

    section = "UPD"
    ai_file = settings.scoring_dir / "ai" / f"PARASTATAL_{section}_AI.xlsx"
    ai = AITemplate(ai_file, ai_file)
    code = next(
        (
            c
            for c, spec in ai.specs.items()
            if spec.score_is_formula and (CITY.casefold(), UNIT.casefold()) in ai._row_map(c)
        ),
        None,
    )
    if code is None:
        pytest.skip("the practice workbook has no calculated question row for the sample unit")
    rec = [
        {
            "city": CITY,
            "parastatal": UNIT,
            "question": code,
            "draft_score": 0.0,
            "decision": "Change",
            "reviewer_score": 3.0,
            "final_score": 3.0,
            "comment": "",
        }
    ]
    final_scoring.build_final(settings, rec, sections=(section,))
    path = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, section)
    row = next(
        r
        for r in final_scoring.read_final(path)
        if r["Question"] == code and r["Agency"] == UNIT.casefold()
    )
    assert (
        row["Status"].startswith("Reviewed, score to enter by hand: 3")
        and row["Final score"] == row["Draft score"]
    )
