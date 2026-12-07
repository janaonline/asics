# ruff: noqa: F811
"""The Step 2 / Step 3 gap in draft mode: a Step 3 quote that fails keeps the Step 2 draft score (Needs
confirmation, with a note), and Step 2 leaves benchmark questions blank. A scripted model; no network."""

import pytest

from asics_agent import benchmark
from asics_agent import draft_mode as dm
from asics_agent import reason_codes as rc
from asics_agent.categories import category_settings
from asics_agent.config import get_settings
from tests.test_draft_mode import ask_draft  # noqa: F401  (fixture)
from tests.test_step2_zero_gate import agency, bank, make_source  # noqa: F401  (fixtures)
from tests.test_template_scoring import _reply, _scorer

FIELDS = dict(
    proposed_score=2.5,
    confidence=dm.NEEDS,
    what_i_checked="Basis: partial evidence | Site crawl: none",
)
BAD_QUOTE = "A sentence that is not in the saved page at all"


def _fail(
    tmp_path,
    monkeypatch,
    *,
    mode="draft",
    fields=FIELDS,
    code="UPD 1a",
    section="UPD",
    score=5,
    **kw,
):
    return _scorer(
        tmp_path,
        monkeypatch,
        section,
        code,
        _reply(score=score, quote=BAD_QUOTE),
        mode=mode,
        answer_fields=fields,
        **kw,
    )


# -- Step 3: the quote check fails -------------------------------------------------------------------------------
def test_a_failed_quote_keeps_the_step2_draft_score_with_needs_confirmation_and_a_note(
    tmp_path, monkeypatch
):
    cell, spec = _fail(tmp_path, monkeypatch)
    assert (
        cell.outcome == "scored" and cell.values[spec.score_column] == 2.5
    )  # Step 2's score, not the model's 5
    comment = cell.values[spec.column_for("comments")]
    assert "AI (confidence: Needs confirmation)" in comment
    assert "Step 2 draft used: Step 3 could not verify the quote." in comment
    assert "couldn't be found word for word" in comment  # the reason is kept
    assert "What I checked: Basis: partial evidence" in comment
    assert "Step 2 draft used" in cell.values[spec.column_for("additional_comments")]
    assert cell.log["step2_draft_used"] is True


def test_the_confidence_and_checked_line_are_read_back_by_compare():
    from asics_agent.scoring import compare as cmp

    text = "AI (confidence: Needs confirmation), from the Step 2 draft (Partially Answered).\nWhat I checked: Basis: x"
    assert cmp._CONFIDENCE_DRAFT.search(text).group(1) == "Needs confirmation"
    assert cmp._CHECKED.search(text).group(1) == "Basis: x"


def test_strict_mode_still_leaves_a_failed_quote_blank(tmp_path, monkeypatch):
    cell, _ = _fail(tmp_path, monkeypatch, mode="strict")
    assert cell.outcome == "needs_person" and cell.kind == "check_failed"


def test_no_step2_score_means_the_row_stays_blank(tmp_path, monkeypatch):
    cell, _ = _fail(tmp_path, monkeypatch, fields=dict(proposed_score=None, confidence=dm.NEEDS))
    assert cell.outcome == "needs_person" and cell.kind == "check_failed"


def test_a_step2_score_the_question_does_not_allow_stays_blank(tmp_path, monkeypatch):
    cell, _ = _fail(
        tmp_path, monkeypatch, fields=dict(proposed_score=3.0, confidence=dm.NEEDS)
    )  # UPD 1a: 0 / 2.5 / 5
    assert cell.outcome == "needs_person"


def test_a_calculated_question_stays_blank_because_a_score_cannot_be_typed(tmp_path, monkeypatch):
    from asics_agent.scoring import template_fill as fill
    from tests.test_template_scoring import _templates

    ai = fill.AITemplate(tmp_path / "x.xlsx", _templates()["SC"])
    calc = next((c for c, s in ai.specs.items() if s.score_is_formula and s.max_score), None)
    assert calc, "the SC template has a calculated question"
    cell, _ = _fail(
        tmp_path,
        monkeypatch,
        code=calc,
        section="SC",
        fields=dict(proposed_score=2.0, confidence=dm.NEEDS),
    )
    assert cell.outcome == "needs_person"


def test_the_models_own_blank_still_stands(tmp_path, monkeypatch):
    cell, _ = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=None, quote=""),
        mode="draft",
        answer_fields=FIELDS,
    )
    assert (
        cell.outcome == "needs_person"
    )  # no quote failure: Step 3's model chose to leave it blank


def test_a_good_quote_is_still_scored_by_step3_itself(tmp_path, monkeypatch):
    cell, spec = _scorer(
        tmp_path, monkeypatch, "UPD", "UPD 1a", _reply(score=5), mode="draft", answer_fields=FIELDS
    )
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 5
    assert "Step 2 draft used" not in cell.values[spec.column_for("comments")]


# -- Step 2: benchmark rows are left for a person ----------------------------------------------------------------
def test_the_benchmark_questions_are_read_from_the_templates_not_listed_in_code():
    codes = benchmark.benchmark_codes(category_settings(get_settings(), "parastatal"))
    assert {"SC 2", "SC 12a", "SC 12b"} <= codes and all(
        c.split()[0] in ("UPD", "SC", "DPG") for c in codes
    )
    import dataclasses

    none = dataclasses.replace(
        category_settings(get_settings(), "parastatal"), scoring_templates=()
    )
    assert benchmark.benchmark_codes(none) == frozenset()  # no templates, no benchmark


@pytest.mark.parametrize("code", ["SC 2", "SC 12a", "SC 12b"])
def test_step2_leaves_a_benchmark_question_blank_in_draft_mode_with_the_reason(
    ask_draft, make_source, code
):
    reply = {
        "sufficiency": "sufficient",
        "answer": "x",
        "proposed_score": 0,
        "zero_checked": True,
        "notes": "CLASS: A1; CONFIDENCE: High; BAND: 0",
    }
    answer, message = ask_draft(code, reply, [make_source("ACT"), make_source("RULES")])
    assert answer.proposed_score is None and message == ""  # no model call, no draft 0
    assert answer.blank_reason == rc.LEFT_FOR_PERSON
    assert answer.status == "Human Verification Required" and "BENCHMARK" in answer.answer
    assert (
        "benchmark" in answer.notes.lower()
        and answer.confidence == ""
        and answer.review_priority is None
    )


def test_strict_mode_does_not_change_for_a_benchmark_question(ask_draft, make_source):
    reply = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    answer, message = ask_draft("SC 2", reply, [make_source("ACT")], mode="strict")
    assert message != "" and "BENCHMARK" not in answer.answer  # the model is asked as before


def test_an_ordinary_question_is_still_drafted(ask_draft, make_source):
    nothing = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    answer, message = ask_draft(
        "UPD 1a", nothing, [make_source("ACT"), make_source("RULES"), make_source("TCP")]
    )
    assert message != "" and answer.proposed_score == 0 and "BENCHMARK" not in answer.answer
