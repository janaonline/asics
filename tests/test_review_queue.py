"""The Review Queue: which rows, in what order, what a reviewer decides, and the reviews file (golden data)."""

import json
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook

from asics_agent import draft_mode as dm
from asics_agent import review_queue as rq
from asics_agent.models import Answer, Parastatal, Question
from asics_agent.scoring import compare as cmp


def _q(raw, text="Is it there?", max_score=5.0):
    return Question(
        id=raw,
        raw_id=raw,
        row=1,
        pillar="UPD",
        pillar_name="UPD",
        text=text,
        tag="SQ",
        max_score=max_score,
    )


def _answer(qid, score, level, priority, why="why", checked="Basis: x | Sources read: A-01"):
    return Answer(
        parastatal_id="AAA",
        question_id=qid,
        proposed_score=score,
        confidence=level,
        review_priority=priority,
        review_reason=why,
        what_i_checked=checked,
        to_check=f"Open: https://x/{qid}",
    )


PARAS = [Parastatal(id="AAA", name="Sample Board", type="water_supply_entity")]


@pytest.fixture
def rows():
    qs = {k: _q(k) for k in ("UPD 1", "UPD 2", "UPD 3", "UPD 4", "UPD 5")}
    answers = [
        _answer("UPD 1", 5.0, dm.HIGH, None),  # High: not queued
        _answer("UPD 2", 0.0, dm.NEEDS, 3),  # a drafted zero, last but one
        _answer("UPD 3", 2.5, dm.NEEDS, 1),  # partial evidence: first
        _answer("UPD 4", 0.0, dm.MEDIUM, 4),  # a Medium zero: queued, last
        _answer("UPD 5", 2.5, dm.MEDIUM, 2),  # a Medium positive: not queued (only zeros)
        _answer("UPD 9", None, dm.NEEDS, 1),  # no draft score: queued
    ]
    return rq.from_answers(answers, qs, PARAS, "Sample City")


def test_the_queue_has_needs_confirmation_rows_and_medium_zeros_sorted_by_priority(rows):
    assert [(r.code, r.priority) for r in rows] == [
        ("UPD 3", 1),
        ("UPD 9", 1),
        ("UPD 2", 3),
        ("UPD 4", 4),
    ]
    assert (
        rows[0].draft == 2.5 and rows[1].draft is None and rows[0].parastatal_name == "Sample Board"
    )


def test_the_sheet_has_the_columns_the_dropdown_and_the_plain_words(rows):
    wb = Workbook()
    wb.active.title = "First"
    rq.write_sheet(wb, rows)
    ws = wb[rq.SHEET]
    head = [c.value for c in ws[1]]
    assert head[:3] == ["Review Priority", "City", "Parastatal"]
    for name in (
        "Draft Score",
        "Confidence",
        "Why not higher",
        "What to check",
        "What I Checked",
        "Reviewer Decision",
        "Reviewer Score",
        "Reviewer Comment",
    ):
        assert name in head
    assert [ws.cell(row=r, column=1).value for r in range(2, 6)] == [1, 1, 3, 4]
    assert any(
        "Agree" in (v.formula1 or "") and "Change" in v.formula1 and "Disagree" in v.formula1
        for v in ws.data_validations.dataValidation
    )
    text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    for line in ("High = sure", "Medium = probably", "Needs confirmation = please check"):
        assert line in text
    assert "1 = check first" in text


def test_a_decision_typed_in_the_sheet_survives_a_rewrite_only_while_the_draft_is_unchanged(
    rows, tmp_path
):
    wb = Workbook()
    rq.write_sheet(wb, rows)
    ws = wb[rq.SHEET]
    ws["L2"], ws["M2"], ws["N2"] = "Change", 5.0, "the Act says so"  # UPD 3 (draft 2.5)
    ws["L4"], ws["M4"] = "Agree", None  # UPD 2 (draft 0)
    path = tmp_path / "w.xlsx"
    wb.save(path)
    wb2 = load_workbook(path)
    rq.write_sheet(wb2, rows)  # the same drafts: the decisions stay
    ws2 = wb2[rq.SHEET]
    assert (ws2["L2"].value, ws2["M2"].value, ws2["N2"].value) == ("Change", 5.0, "the Act says so")
    changed = [dm_row for dm_row in rows]
    changed[0] = rq.QueueRow(**{**changed[0].__dict__, "draft": 3.75})  # the model now drafts 3.75
    wb3 = load_workbook(path)
    rq.write_sheet(wb3, changed)
    assert wb3[rq.SHEET]["L2"].value is None  # a new draft needs a new decision
    assert wb3[rq.SHEET]["L4"].value == "Agree"


def test_final_scores_follow_the_decision():
    assert rq.final_score("Agree", 2.5, None) == 2.5
    assert rq.final_score("Agree", None, None) is None
    assert rq.final_score("Change", 2.5, 5) == 5.0 and rq.final_score("Disagree", 0, 2.5) == 2.5
    assert rq.final_score("Change", 2.5, None) is None  # no score typed: not usable as golden data
    assert rq.final_score("", 2.5, 5) is None


def test_decisions_are_read_saved_once_and_read_as_golden_data(rows, tmp_path):
    wb = Workbook()
    rq.write_sheet(wb, rows)
    ws = wb[rq.SHEET]
    ws["L2"], ws["M2"], ws["N2"] = "Change", 5.0, "c"
    ws["L3"] = "Agree"  # UPD 9: no draft score, so Agree has no final score
    ws["L4"], ws["M4"] = "Disagree", 1.0
    ws["L5"] = "Maybe"  # not a decision
    path = tmp_path / "ASICS_answers.xlsx"
    wb.save(path)
    records = rq.read_decisions(path, category="parastatal")
    assert [(r["question"], r["decision"], r["final_score"]) for r in records] == [
        ("UPD 3", "Change", 5.0),
        ("UPD 9", "Agree", None),
        ("UPD 2", "Disagree", 1.0),
    ]
    target = tmp_path / "outputs" / "reviews" / "reviews.jsonl"
    assert rq.append_reviews(target, records) == 3
    assert rq.append_reviews(target, records) == 0  # saved once
    lines = [json.loads(x) for x in target.read_text().splitlines()]
    assert lines[0]["city"] == "Sample City" and lines[0]["source"] == "ASICS_answers.xlsx"
    gold = rq.golden(target)
    assert len(gold) == 2  # the row without a final score is not golden data
    key = (rq._norm("Sample City"), rq._norm("Sample Board"), rq._norm("UPD 3"))
    assert gold[key]["final_score"] == 5.0
    assert rq.reviews_path("/x/outputs").as_posix() == "/x/outputs/reviews/reviews.jsonl"
    target.write_text(target.read_text() + "not json\n")
    assert len(rq.load_records(target)) == 3  # a damaged line is skipped


def _crow(
    code,
    score,
    level,
    priority=None,
    checked="Basis: a gap | Missing: Rules | Local index search for “plan consult”: 3 | Site crawl: none",
):
    return cmp.CompareRow(
        city="Sample City",
        unit="AAA",
        unit_type="x",
        code=code,
        section="UPD",
        status="only AI",
        question="Is it there?",
        max_score=5.0,
        ai_score=score,
        ai_level=level,
        ai_checked=checked,
        ai_priority=priority,
        ai_citation_url="https://x/doc",
        ai_where_to_find="Page 3.",
    )


def test_the_compare_queue_reads_only_draft_rows_and_says_what_to_check():
    rows = [
        _crow("UPD 1", 5.0, dm.HIGH),
        _crow("UPD 2", 2.5, dm.NEEDS, 1),
        _crow("UPD 3", 0.0, dm.NEEDS),
        _crow("UPD 4", None, dm.NEEDS),
        cmp.CompareRow(
            city="C",
            unit="AAA",
            unit_type="x",
            code="UPD 5",
            section="UPD",
            status="only AI",
            ai_score=2.5,
        ),
    ]
    queue = rq.from_compare(rows, "Sample City")
    assert [r.code for r in queue] == ["UPD 2", "UPD 4", "UPD 3"]
    first = queue[0]
    assert first.why == "a gap" and "Open: https://x/doc" in first.to_check
    assert (
        "Find: Rules" in first.to_check
        and "plan consult" in first.to_check
        and "Page 3." in first.to_check
    )
    assert queue[-1].priority == 3  # a zero whose only gap is a document or the crawl


def test_the_compare_workbook_gets_a_review_queue_and_keeps_decisions(tmp_path):
    comp = cmp.Comparison("Sample City", rows=[_crow("UPD 2", 2.5, dm.NEEDS, 1)])
    path = tmp_path / "compare.xlsx"
    cmp.write_comparison(comp, path)
    wb = load_workbook(path)
    assert rq.SHEET in wb.sheetnames
    wb[rq.SHEET]["L2"], wb[rq.SHEET]["M2"] = "Change", 4.0
    wb.save(path)
    cmp.write_comparison(comp, path)  # regenerated: the decision stays
    assert load_workbook(path)[rq.SHEET]["L2"].value == "Change"
    strict = cmp.Comparison(
        "Sample City",
        rows=[
            cmp.CompareRow(
                city="C",
                unit="AAA",
                unit_type="x",
                code="UPD 5",
                section="UPD",
                status="only AI",
                ai_score=2.5,
            )
        ],
    )
    cmp.write_comparison(strict, tmp_path / "strict.xlsx")
    assert (
        rq.SHEET not in load_workbook(tmp_path / "strict.xlsx").sheetnames
    )  # a strict run has no queue


def test_the_step2_workbook_gets_the_queue_and_the_label_help_in_draft_mode_only(
    run_steps, services
):
    import dataclasses

    services.settings = dataclasses.replace(services.settings, answer_mode="draft")
    run_steps("sources")
    result = run_steps("answers")
    wb = load_workbook(result["output_workbook"])
    assert rq.SHEET in wb.sheetnames
    scoring = next(w for w in wb.worksheets if w.title.startswith("Scoring - "))
    head = [c.value for c in scoring[1]]
    assert "What I Checked" in head and "Review Priority" in head
    guide = " ".join(
        str(c.value) for row in wb["How to Review"].iter_rows() for c in row if c.value
    )
    assert "High = sure" in guide and "Needs confirmation = please check" in guide
    levels = {r[head.index("Confidence")] for r in scoring.iter_rows(min_row=2, values_only=True)}
    assert levels & set(dm.LEVELS)
    assert not (levels - set(dm.LEVELS) - {None, ""})  # no old "Low" word in a draft run


def test_a_strict_run_writes_no_review_queue(run_steps):
    run_steps("sources")
    wb = load_workbook(run_steps("answers")["output_workbook"])
    assert rq.SHEET not in wb.sheetnames
    assert SimpleNamespace  # (kept for the import)
