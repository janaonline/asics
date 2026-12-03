"""Draft-mode evaluation: coverage, agreement, false zeros, the share to check, the "after review" agreement, the
reviews file as golden data and the free simulation. No model call."""

import importlib.util

import pytest

from asics_agent import draft_eval as de
from asics_agent import draft_mode as dm
from asics_agent import review_queue as rq
from asics_agent.config import PROJECT_ROOT


def _i(golden, score, level="", city="A", section="UPD", step="Step 2"):
    return de.Item(city=city, section=section, step=step, golden=golden, score=score, level=level)


ITEMS = [
    _i(5, 5, dm.HIGH),  # right
    _i(5, 2.5, dm.MEDIUM),  # wrong, positive
    _i(0, 0, dm.MEDIUM),  # a Medium zero: right, and queued
    _i(0, 0, dm.NEEDS),  # right, queued
    _i(5, 0, dm.NEEDS),  # a false zero, queued
    _i(2.5, None, dm.NEEDS),  # no draft score, queued
    _i(1, None, de.LEFT),  # left for a person: not handled
    _i(1, 1, ""),  # a strict row: answered, no confidence
]


def test_metrics_count_coverage_agreement_false_zeros_and_the_review_share():
    m = de.metrics(ITEMS)
    assert m["rows"] == 8 and m["drafted"] == 6 and m["coverage"] == "6 of 8 (75%)"
    assert m["agree"] == 4 and m["agreement"] == "4 of 6 (67%)"
    assert m["false_zeros"] == 1
    assert (
        m["review"] == 4 and m["review_share"] == "4 of 8 (50%)"
    )  # the Medium zero, two NC zeros, the blank NC
    # after review: handled = 6 drafted + the NC row without a score = 7; the 3 NC rows count as right, and so
    # do the High row and the strict row; only the wrong Medium row does not
    assert m["after_review_n"] == 7 and m["after_review"] == "6 of 7 (86%)"


def test_tolerance_is_the_projects():
    assert _i(3.33, 3.33).agrees and _i(3.33, 3.34).agrees and not _i(3.33, 3.0).agrees


def test_groups_cover_confidence_city_section_and_step():
    items = [
        _i(5, 5, dm.HIGH, "A", "UPD", "Step 2"),
        _i(0, 0, dm.NEEDS, "B", "DPG", "Step 3"),
        _i(1, 1, "", "B", "SC", "Step 3"),
    ]
    names = {(t["level"], t["group"]) for t in de.table(items)}
    assert {
        ("Overall", "all"),
        ("Confidence", "High"),
        ("Confidence", "Needs confirmation"),
        ("Confidence", "no confidence (strict row)"),
        ("City", "A"),
        ("City", "B"),
        ("Section", "DPG"),
        ("Step", "Step 3"),
    } <= names
    assert ("Confidence", "Medium") not in names  # an empty group is not shown


def test_the_earlier_low_word_is_needs_confirmation_and_unknown_words_are_nothing():
    assert (
        de.level_of("Low") == dm.NEEDS and de.level_of("High") == dm.HIGH and de.level_of("") == ""
    )
    assert de.level_of("Very high") == ""


@pytest.mark.parametrize(
    "facts, expected",
    [
        ({"code": "SC 2", "benchmark": True}, (None, de.LEFT)),
        ({"code": "UPD 9", "zero_kind": "none"}, (None, de.LEFT)),
        (
            {"ai": 5.0, "zero_kind": "none"},
            (5.0, ""),
        ),  # an answer with no zero condition stays as it is
        (
            {
                "ai": 2.5,
                "status": "Answered — Verified Source",
                "zero_kind": "absence",
                "zero_state": "allowed",
            },
            (2.5, dm.HIGH),
        ),
        (
            {
                "ai": 2.5,
                "status": "Answered — Verified Source",
                "zero_kind": "absence",
                "zero_state": "missing",
            },
            (2.5, dm.MEDIUM),
        ),
        (
            {
                "ai": 2.5,
                "status": "Partially Answered",
                "zero_kind": "absence",
                "zero_state": "allowed",
            },
            (2.5, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Partially Answered",
                "zero_kind": "absence",
                "zero_state": "missing",
            },
            (None, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "absence",
                "zero_state": "missing",
                "crawl": "incomplete",
            },
            (0.0, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "absence",
                "zero_state": "allowed",
                "crawl": "complete",
            },
            (0.0, dm.MEDIUM),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "absence",
                "zero_state": "allowed",
                "crawl": "complete",
                "archived": True,
            },
            (0.0, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "absence",
                "zero_state": "allowed",
                "crawl": "complete",
                "own_hits": 2,
            },
            (None, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "absence",
                "zero_state": "blocked_by_scan",
            },
            (None, dm.NEEDS),
        ),
        (
            {
                "ai": None,
                "status": "Insufficient Evidence",
                "zero_kind": "condition",
                "zero_state": "allowed",
            },
            (None, dm.NEEDS),
        ),
    ],
)
def test_the_free_simulation_applies_the_rules_as_written(facts, expected):
    score, level, _ = de.simulate(facts)
    assert (score, level) == expected


# -- the eval report ----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def report():
    spec = importlib.util.spec_from_file_location(
        "eval_report", PROJECT_ROOT / "scripts" / "eval_report.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_reviewers_final_score_replaces_the_persons_as_golden_data(report, tmp_path):
    data = {
        "golden": {
            (rq._norm("Sample City"), rq._norm("AAA"), rq._norm("UPD 3")): {"final_score": 4.0}
        },
        "cities": {"Sample City": {"unit_ids": {"aaa": "AAA", "sample board": "AAA"}}},
    }
    row = {"city": "Sample City", "parastatal": "AAA", "question": "UPD 3", "human_score": 2.5}
    assert report.golden_for(data, row) == (4.0, True)
    assert report.golden_for(data, {**row, "question": "UPD 4"}) == (2.5, False)
    data["golden"] = {
        (rq._norm("Sample City"), rq._norm("Sample Board"), rq._norm("UPD 3")): {"final_score": 1.0}
    }
    assert report.golden_for(data, row) == (
        1.0,
        True,
    )  # the reviews file holds the agency's full name


def test_the_simulation_on_the_25_nov_run_reproduces_the_phase_a_numbers(report):
    """The free simulation on the committed 25 Nov Step 2 and Step 3 files and the eval set: the numbers that were
    reported before the build. Skipped when those files are not in the checkout."""
    answers = (
        PROJECT_ROOT
        / "outputs"
        / "Parastatal"
        / "cities"
        / "Bengaluru"
        / "answers"
        / "20261125-075942-d140"
    )
    if (
        not answers.exists()
        or not (PROJECT_ROOT / "scoring" / "2027" / "ai" / "PARASTATAL_UPD_AI.xlsx").exists()
    ):
        pytest.skip("the 25 Nov run is not in this checkout")
    from asics_agent import eval_view

    latest = max(answers.parent.glob("*"), key=lambda p: p.name)
    if eval_view.run_mode(latest) == "draft":
        pytest.skip(
            "the live Step 2 and Step 3 files are a draft-mode run now; the 25 Nov numbers were reported then"
        )
    import yaml

    rows = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text())["rows"]
    data = report.load_everything()
    m = de.metrics(report.simulate_items(rows, data))
    assert (m["rows"], m["drafted"], m["agree"], m["false_zeros"], m["review"]) == (
        201,
        106,
        92,
        2,
        176,
    )
    assert m["after_review"] == "196 of 199 (98%)"
    test = de.metrics(report.simulate_items([r for r in rows if r["split"] == "test"], data))
    assert (test["drafted"], test["agree"], test["false_zeros"]) == (54, 48, 1)
    strict = [i for i in report.draft_items(rows, data, "Step 3") if i.drafted]
    assert (len(strict), sum(i.agrees for i in strict)) == (
        38,
        27,
    )  # the strict baseline, as hand-calculated


# -- the report sheets from a draft-mode run ------------------------------------------------------------------
def _data():
    from types import SimpleNamespace as NS

    step2 = {
        ("AAA", "UPD 1"): {
            "score": 5.0,
            "confidence": "High",
            "checked": "Basis: x",
            "status": "Answered — Verified Source",
        },
        ("AAA", "UPD 2"): {
            "score": 0.0,
            "confidence": "Needs confirmation",
            "checked": "Basis: y",
            "status": "Insufficient Evidence",
        },
        ("AAA", "UPD 3"): {
            "score": None,
            "confidence": "Needs confirmation",
            "checked": "Basis: z",
            "status": "Partially Answered",
        },
        ("AAA", "UPD 4"): {
            "score": 1.0,
            "confidence": "High",
            "checked": "",
            "status": "Answered — Verified Source",
        },  # strict row
    }
    rows = {
        ("AAA", "UPD 1"): NS(ai_score=5.0, ai_score_from="Step 3", ai_level="High"),
        ("AAA", "UPD 2"): NS(ai_score=0.0, ai_score_from="Step 3", ai_level="Needs confirmation"),
        ("AAA", "UPD 3"): NS(ai_score=None, ai_score_from="", ai_level=""),
        ("AAA", "UPD 4"): NS(ai_score=1.0, ai_score_from="Step 3", ai_level=""),
    }
    return {
        "cities": {
            "City": {
                "step2": step2,
                "rows": rows,
                "unit_ids": {"aaa": "AAA", "sample board": "AAA"},
            }
        },
        "golden": {(rq._norm("City"), rq._norm("AAA"), rq._norm("UPD 2")): {"final_score": 2.5}},
    }


EVAL_ROWS = [
    {
        "city": "City",
        "parastatal": "AAA",
        "question": q,
        "section": "UPD",
        "split": "dev",
        "human_score": h,
    }
    for q, h in (("UPD 1", 5.0), ("UPD 2", 0.0), ("UPD 3", 2.5), ("UPD 4", 1.0))
]


def test_draft_items_read_the_level_only_from_a_draft_run_and_use_the_reviewers_score(report):
    items = report.draft_items(EVAL_ROWS, _data(), "Step 2")
    by = {i.code: i for i in items}
    assert (
        by["UPD 1"].level == dm.HIGH and by["UPD 2"].level == dm.NEEDS and by["UPD 3"].score is None
    )
    assert (
        by["UPD 4"].level == ""
    )  # a strict-mode row carries no confidence, whatever the old word was
    assert (
        by["UPD 2"].golden == 2.5 and by["UPD 1"].golden == 5.0
    )  # the reviewer's final score replaces the person's
    step3 = {i.code: i for i in report.draft_items(EVAL_ROWS, _data(), "Step 3")}
    assert step3["UPD 1"].level == dm.HIGH and step3["UPD 3"].score is None


def test_the_report_gets_a_draft_sheet_per_step_and_a_reviewed_sheet(report, tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    items = report.draft_items(EVAL_ROWS, _data(), "Step 2")
    report.draft_sheet(wb, "Draft mode Step 2", items, "note")
    ws = wb["Draft mode Step 2"]
    head = [c.value for c in ws[1]]
    assert (
        head[:5] == ["Level", "Group", "Rows", "Draft score", "Coverage"]
        and "After review (agreement)" in head
    )
    groups = {(r[0], r[1]) for r in ws.iter_rows(min_row=2, values_only=True) if r[0]}
    assert (
        ("Confidence", "High") in groups
        and ("City", "City") in groups
        and ("Section", "UPD") in groups
    )
    reviewed = report.reviewed_items(_data())
    assert [(i.code, i.golden, i.split, i.level) for i in reviewed] == [
        ("UPD 2", 2.5, "reviewed", dm.NEEDS)
    ]
