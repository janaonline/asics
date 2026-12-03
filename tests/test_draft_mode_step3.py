"""Draft mode in Step 3: a gate lowers the confidence instead of leaving the row, a Step 2 draft zero is written
without a model call, and the comment carries the confidence and what was checked. A fixed reply replaces the model."""
# ruff: noqa: F811  (the fixtures imported from test_step2_zero_gate are used by name)

from asics_agent import draft_mode as dm
from asics_agent.scoring.compare import step3_from_templates  # noqa: F401
from tests.test_template_scoring import (  # noqa: F401
    SOURCE_TEXT,
    _all_required,
    _reply,
    _scorer,
    _tagged,
)


def test_strict_mode_still_leaves_a_zero_without_its_sources_for_a_person(tmp_path, monkeypatch):
    cell, _ = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=0),
        required=True,
        sources=[_tagged(tmp_path, 1, "ACT", SOURCE_TEXT)],
    )
    assert cell.outcome == "needs_person" and cell.kind == "zero_gate"


def test_draft_mode_writes_the_zero_with_needs_confirmation_instead(tmp_path, monkeypatch):
    cell, spec = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=0, quote=""),
        required=True,
        sources=[_tagged(tmp_path, 1, "ACT", SOURCE_TEXT)],
        mode="draft",
    )
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 0
    comment = cell.values[spec.column_for("comments")]
    assert "AI (confidence: Needs confirmation)" in comment and "DRAFT ZERO" in comment
    assert "What I checked:" in comment and "Missing:" in comment


def test_draft_mode_a_positive_score_with_a_quote_still_scores_and_the_gaps_lower_the_level(
    tmp_path, monkeypatch
):
    cell, spec = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=2.5),
        required=True,
        sources=[_tagged(tmp_path, 1, "ACT", SOURCE_TEXT)],
        mode="draft",
    )
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 2.5
    assert (
        "AI (confidence: Medium)" in cell.values[spec.column_for("comments")]
    )  # a required source is missing


def test_draft_mode_a_partial_step2_answer_gives_needs_confirmation(tmp_path, monkeypatch):
    cell, spec = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=2.5),
        required=True,
        sources=_all_required(tmp_path, SOURCE_TEXT),
        status="Partially Answered",
        mode="draft",
    )
    assert cell.outcome == "scored"
    assert "AI (confidence: Needs confirmation)" in cell.values[spec.column_for("comments")]


def test_draft_mode_a_positive_score_without_a_quote_is_still_discarded(tmp_path, monkeypatch):
    cell, _ = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=2.5, quote="Nothing like this is written"),
        required=True,
        sources=_all_required(tmp_path, SOURCE_TEXT),
        mode="draft",
    )
    assert cell.outcome == "needs_person" and cell.kind == "check_failed"


def test_draft_mode_the_model_proposing_no_score_becomes_a_draft_zero_when_nothing_relevant_was_found(
    tmp_path, monkeypatch
):
    cell, spec = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=None, quote=""),
        required=True,
        sources=_all_required(tmp_path),
        mode="draft",
    )
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 0


def test_a_step2_draft_zero_is_written_without_a_model_call(tmp_path, monkeypatch):
    fields = dict(
        proposed_score=0.0,
        confidence=dm.NEEDS,
        what_i_checked="Sources read: none | Site crawl: none",
    )
    cell, spec = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=5),
        status="Insufficient Evidence",
        answer_fields=fields,
        mode="draft",
    )
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 0
    comment = cell.values[spec.column_for("comments")]
    assert (
        "DRAFT ZERO from Step 2" in comment
        and "Sites crawl" not in comment
        and "Site crawl: none" in comment
    )
    assert "AI (confidence: Needs confirmation)" in comment


def test_without_a_draft_zero_no_evidence_is_still_left_for_a_person_in_draft_mode(
    tmp_path, monkeypatch
):
    cell, _ = _scorer(
        tmp_path,
        monkeypatch,
        "UPD",
        "UPD 1a",
        _reply(score=5),
        status="Insufficient Evidence",
        mode="draft",
    )
    assert cell.outcome == "needs_person" and cell.kind == "no_evidence"
    cell, _ = _scorer(
        tmp_path, monkeypatch, "UPD", "UPD 1a", _reply(score=5), status="Insufficient Evidence"
    )  # strict
    assert cell.outcome == "needs_person" and cell.kind == "no_evidence"


def test_compare_reads_the_draft_confidence_from_the_comment():
    from asics_agent.scoring import compare as cmp

    comment = (
        "AI (confidence: Needs confirmation), from Step 2 answer (Partially Answered) and X-01: ok"
    )
    assert cmp._CONFIDENCE.search(comment) is None
    assert cmp._CONFIDENCE_DRAFT.search(comment).group(1) == "Needs confirmation"
    assert cmp._CONFIDENCE.search("AI (low confidence), from").group(1) == "low"


def test_dpg_7c_takes_the_top_level_written_as_3_for_a_max_score_of_3_33(tmp_path, monkeypatch):
    cell, spec = _scorer(tmp_path, monkeypatch, "DPG", "DPG 7c", _reply(score=3), mode="strict")
    assert cell.outcome == "scored" and cell.values[spec.score_column] == 3.33
