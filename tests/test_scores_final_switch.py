"""The Scores page's Draft / Final switch: which scoring files the Scores page, the Compare workbook and the
consolidated view read, the default, and the label on screen. Fixtures only; needs LibreOffice for the Final files."""
# ruff: noqa: F811  (fixtures imported from other test modules are used by name)

import os

from streamlit.testing.v1 import AppTest

from asics_agent.scoring import compare_run
from asics_agent.scoring import final as final_scoring
from asics_agent.scoring.template_fill import ai_path, info_path, read_info
from tests.test_human_submissions import CITY, UNIT
from tests.test_reviews import _typed_codes, needs_calc, settings  # noqa: F401  (fixtures)


def _decision(code, score=2.5):
    return {
        "city": CITY,
        "parastatal": UNIT,
        "question": code,
        "draft_score": 0.0,
        "decision": "Change",
        "reviewer_score": score,
        "final_score": score,
        "label": "Change",
        "comment": "c",
    }


def _final(settings, score=2.5):
    code = _typed_codes(settings, "UPD", 1)[0]
    final_scoring.build_final(settings, [_decision(code, score)])
    return code


def scores_script():
    import streamlit as st

    import compare_page

    compare_page.render(st.session_state["settings"], None, st.session_state["city"])


def _touch_newer(path, seconds=120):
    """Make the file newer than everything built so far (a Step 3 run after the review)."""
    import time

    now = time.time() + seconds
    os.utime(path, (now, now))


# -- which files are read ----------------------------------------------------------------------------------------
def test_without_a_final_file_every_view_reads_the_ai_files_only(settings):
    state = compare_run.final_state(settings)
    assert not state.available and not state.usable and "No Final scoring file" in state.reason
    assert compare_run.default_source(settings) == "draft"
    assert compare_run.ai_files(settings) == compare_run.ai_files(
        settings, "final"
    )  # nothing to switch to
    assert all(p.parent.name == "ai" for p in compare_run.ai_files(settings, "final"))


@needs_calc
def test_a_current_final_set_is_the_default_and_the_final_files_are_read(settings):
    _final(settings)
    state = compare_run.final_state(settings)
    assert state.available and state.current and state.usable
    assert compare_run.default_source(settings) == "final"
    draft, final = compare_run.ai_files(settings, "draft"), compare_run.ai_files(settings, "final")
    assert {p.parent.name for p in draft} == {"ai"} and {p.parent.name for p in final} == {"final"}
    assert [p.name.replace("_FINAL", "_AI") for p in final] == [p.name for p in draft]


@needs_calc
def test_a_final_file_older_than_the_ai_file_is_not_the_default(settings):
    _final(settings)
    _touch_newer(
        ai_path(settings.scoring_dir, settings.scoring_code, "UPD")
    )  # Step 3 ran after the review
    state = compare_run.final_state(settings)
    assert state.available and not state.current and not state.usable
    assert "older than the AI file" in state.reason and "PARASTATAL_UPD_FINAL.xlsx" in state.reason
    assert compare_run.default_source(settings) == "draft"


@needs_calc
def test_a_section_without_a_final_file_is_not_a_complete_set(settings):
    _final(settings)
    final_scoring.final_path(settings.scoring_dir, settings.scoring_code, "SC").unlink()
    state = compare_run.final_state(settings)
    assert (
        not state.available
        and "missing for SC" in state.reason
        and compare_run.default_source(settings) == "draft"
    )
    files = compare_run.ai_files(settings, "final")  # SC falls back to the AI's own file
    assert sorted(p.parent.name for p in files) == ["ai", "final", "final"]


@needs_calc
def test_a_final_file_without_its_record_still_works_and_uses_the_ai_files_record(settings):
    _final(settings)
    final = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, "UPD")
    assert (
        read_info(final).get("final") is True
        and read_info(final)["final_of"] == "PARASTATAL_UPD_AI.xlsx"
    )
    info_path(final).unlink()  # a Final file made before records were written
    assert read_info(final) == {}
    ai_info = read_info(ai_path(settings.scoring_dir, settings.scoring_code, "UPD"))
    assert compare_run._info(final) == ai_info and ai_info  # the AI file's record stands in
    assert compare_run.final_state(settings).usable  # nothing else needed the record
    view = compare_run.load_view(settings, CITY, [], "final")  # reads without error
    assert view.source == "final" and not [n for n in view.notes if "Traceback" in n]


@needs_calc
def test_the_view_the_consolidated_tables_and_the_compare_workbook_follow_the_switch(settings):
    code = _final(settings, 1.25)
    draft = compare_run.load_view(settings, CITY, [], "draft")
    final = compare_run.load_view(settings, CITY, [], "final")
    assert draft.source == "draft" and final.source == "final"
    assert all(p.parent.name == "ai" for p in draft.ai_paths) and all(
        p.parent.name == "final" for p in final.ai_paths
    )
    assert draft.comparison.ai_source == "draft" and final.comparison.ai_source == "final"
    by = lambda view: {(r.unit, r.code): r for r in view.comparison.rows}  # noqa: E731
    assert by(final)[(UNIT, code)].ai_score == 1.25  # the reviewer's score on the AI side
    assert by(draft)[(UNIT, code)].ai_score != 1.25
    other = [k for k in by(draft) if k != (UNIT, code) and by(draft)[k].ai_score is not None]
    assert other and all(
        by(final)[k].ai_score == by(draft)[k].ai_score for k in other
    )  # unreviewed rows: the draft
    assert final.tables and draft.tables  # the consolidated view reads whichever set is chosen
    path_d, path_f = (
        compare_run.comparison_workbook(settings, draft),
        compare_run.comparison_workbook(settings, final),
    )
    assert path_d.name.endswith("_human_vs_ai.xlsx") and path_f.name.endswith(
        "_human_vs_final.xlsx"
    )
    from openpyxl import load_workbook

    summary = {
        r[0]: r[1]
        for r in load_workbook(path_f)["Summary"].iter_rows(values_only=True)
        if r and r[0]
    }
    assert "FINAL scores" in summary["AI side"]
    assert (
        "DRAFT scores"
        in {
            r[0]: r[1]
            for r in load_workbook(path_d)["Summary"].iter_rows(values_only=True)
            if r and r[0]
        }["AI side"]
    )


# -- the page ----------------------------------------------------------------------------------------------------
def _page(settings):
    at = AppTest.from_function(scores_script, default_timeout=300)
    at.session_state["settings"] = settings
    at.session_state["city"] = CITY
    return at.run()


def _text(at):
    return " ".join(m.value for m in at.markdown) + " " + " ".join(c.value for c in at.caption)


def test_the_page_shows_draft_and_no_switch_when_there_is_no_final_file(settings):
    at = _page(settings)
    assert not at.exception, at.exception
    assert "Showing DRAFT scores" in _text(at) and "Showing FINAL" not in _text(at)
    assert "cmp-source" not in [r.key for r in at.radio]


@needs_calc
def test_the_page_defaults_to_final_when_a_current_final_file_exists_and_the_switch_changes_the_label(
    settings,
):
    _final(settings)
    at = _page(settings)
    assert not at.exception, at.exception
    assert at.radio(key="cmp-source").value == "final"
    assert "Showing FINAL scores" in _text(at) and "reviewer's score" in _text(at)
    at.radio(key="cmp-source").set_value("draft").run()
    assert not at.exception, at.exception
    assert "Showing DRAFT scores" in _text(at) and "Showing FINAL" not in _text(at)


@needs_calc
def test_the_page_defaults_to_draft_when_the_final_file_is_older_and_says_why(settings):
    _final(settings)
    _touch_newer(ai_path(settings.scoring_dir, settings.scoring_code, "DPG"))
    at = _page(settings)
    assert not at.exception, at.exception
    assert at.radio(key="cmp-source").value == "draft"
    assert "older than the AI file" in _text(at) and "Showing DRAFT scores" in _text(at)
    at.radio(key="cmp-source").set_value("final").run()
    assert any(
        "older than the AI file" in w.value for w in at.warning
    )  # choosing it anyway is allowed, with a warning
    assert "Showing FINAL scores" in _text(at)
