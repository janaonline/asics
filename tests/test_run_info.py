"""The answer mode and the Run Info sheet: what a file says about the run that made it.

Free: scripted AI, made-up city, temp folders. Real workbooks under outputs/ and scoring/ are never opened for writing.
"""

import dataclasses
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from asics_agent import run_info as ri
from asics_agent.bank_version import bank_version
from asics_agent.categories import category_settings, load_bank
from asics_agent.config import get_settings
from asics_agent.scoring import compare as cmp
from asics_agent.scoring import compare_run
from asics_agent.scoring import template_fill as fill
from asics_agent.scoring.phase2 import phase2_status
from asics_agent.scoring.recalc import soffice
from asics_agent.sources_workbook import read_sources_workbook, sources_path, workspace_for

needs_calc = pytest.mark.skipif(soffice() is None, reason="LibreOffice is not installed")
CITY = "Sample City A"


# -- the helpers ------------------------------------------------------------------------------------------------
def test_an_old_file_is_unknown_never_strict():
    for blank in (None, "", "  ", "loose", 0):
        assert ri.norm_mode(blank) == "unknown"
    assert ri.norm_mode(" Draft ") == "draft" and ri.norm_mode("STRICT") == "strict"
    assert ri.step3_mode({}) == "unknown" and ri.step3_mode({"answer_mode": "draft"}) == "draft"
    assert ri.step3_mode(None) is None  # no record at all: nothing to show


def test_mode_note_is_empty_only_when_the_modes_match():
    assert ri.mode_note("draft", "draft") is None
    assert ri.mode_note("strict", "strict") is None
    assert (
        ri.mode_note("draft", "strict", "The Step 2 answers file")
        == "The Step 2 answers file was made in draft mode, but the setting now is strict."
    )
    unknown = ri.mode_note(None, "draft")
    assert "unknown" in unknown and "strict" not in unknown.replace("setting now is draft", "")
    assert ri.mode_note("unknown", "unknown") is not None  # unknown never counts as a match


def test_the_warning_text_for_mixed_modes():
    assert ri.mode_warnings("draft", "draft", "draft") == []
    assert ri.mode_warnings(None, None, "draft") == []  # no files, nothing to warn about
    both = ri.mode_warnings("draft", "strict", "draft")
    assert any("Step 2 was run in draft mode and Step 3 in strict mode" in n for n in both)
    assert any(
        "The Step 3 scoring file was made in strict mode, but the setting now is draft" in n
        for n in both
    )
    assert not any("Step 2 answers file was made" in n for n in both)  # Step 2 matches the setting
    old = ri.mode_warnings("unknown", "draft", "draft")
    assert any("unknown" in n for n in old) and not any("strict" in n for n in old)
    only3 = ri.mode_warnings(None, "strict", "draft")
    assert len(only3) == 1 and "Step 3 scoring file" in only3[0]
    mixed = ri.mode_warnings("draft", ri.combine_modes(["draft", "strict"]), "draft")
    assert any("different answer modes" in n for n in mixed)


def test_combine_and_text():
    assert ri.combine_modes([]) is None
    assert ri.combine_modes(["draft", "draft"]) == "draft"
    assert ri.combine_modes(["draft", "strict"]) == "mixed"
    assert (
        ri.combine_modes(["draft", None]) == "mixed"
    )  # a file with no key is unknown, so it differs
    assert (
        ri.modes_text("draft", None, "strict")
        == "Step 2: draft; Step 3: no file; setting now: strict"
    )
    assert ri.modes_text("bogus", "draft", "draft").startswith("Step 2: unknown")


def test_step2_mode_reads_the_run_summary(tmp_path):
    book = tmp_path / "run1" / "ASICS_Parastatal_X_Phase2.xlsx"
    book.parent.mkdir()
    assert ri.step2_mode(None) is None
    assert ri.step2_mode(book) == "unknown"  # no run_summary.json at all
    (book.parent / "run_summary.json").write_text(json.dumps({"answer_mode": "draft"}))
    assert ri.step2_mode(book) == "draft"
    (book.parent / "run_summary.json").write_text(
        json.dumps({"bank_version": {}})
    )  # an older run: no key
    assert ri.step2_mode(book) == "unknown"
    (book.parent / "run_summary.json").write_text("not json")
    assert ri.step2_mode(book) == "unknown"


# -- the Step 1 and Step 2 workbooks -------------------------------------------------------------------------------
def _facts(services, state_questions=None):
    settings = services.settings
    bank, _ = load_bank(settings)
    return settings, bank_version(settings.question_bank, bank)


def test_step_1_writes_run_info_last_and_the_summary_fields(run_steps, services):
    run_steps("sources")
    ws_dir = workspace_for(services.settings.outputs_dir, CITY)
    path = sources_path(ws_dir, CITY)
    wb = load_workbook(path)
    assert wb.sheetnames[-1] == ri.SHEET and wb.sheetnames.count(ri.SHEET) == 1
    info = ri.read_sheet(path)
    settings, version = _facts(services)
    assert info[ri.BANK_HASH] == version.content_hash
    assert info[ri.BANK_VERSION] == version.version and info[ri.BANK_FILE]
    assert info[ri.MODE] == "strict"  # the test session runs strict (conftest)
    assert info[ri.CUTOFF] == "2026-08-31"
    assert info[ri.MODEL] and info[ri.RUN_ID] and info[ri.STEP].startswith("Step 1")
    summary = json.loads((ws_dir / "sources_summary.json").read_text())
    assert summary["answer_mode"] == "strict" and summary["law_cutoff"] == "2026-08-31"
    assert summary["bank_version"]["content_hash"] == version.content_hash


def test_the_sources_reader_ignores_the_sheet_and_a_second_run_keeps_one_sheet(run_steps, services):
    run_steps("sources")
    ws_dir = workspace_for(services.settings.outputs_dir, CITY)
    path = sources_path(ws_dir, CITY)
    before = read_sources_workbook(path, ws_dir / "evidence")
    run_steps("sources")  # Step 1 again: the sheet is replaced, not doubled
    wb = load_workbook(path)
    assert wb.sheetnames[-1] == ri.SHEET and wb.sheetnames.count(ri.SHEET) == 1
    after = read_sources_workbook(path, ws_dir / "evidence")
    assert [len(x) for x in before[:2]] == [
        len(x) for x in after[:2]
    ]  # the same parastatals and citations
    assert before[0] and before[1]


@pytest.mark.parametrize("mode", ["strict", "draft"])
def test_step_2_writes_run_info_last_and_every_reader_still_loads(run_steps, services, mode):
    services.settings = dataclasses.replace(services.settings, answer_mode=mode)
    run_steps("sources")
    result = run_steps("answers")
    book = Path(result["output_workbook"])
    wb = load_workbook(book)
    assert (
        wb.sheetnames[-1] == ri.SHEET and wb.sheetnames.count(ri.SHEET) == 1
    )  # also after Review Queue
    if mode == "draft":
        assert "Review Queue" in wb.sheetnames
    info = ri.read_sheet(book)
    assert info[ri.MODE] == mode and info[ri.CUTOFF] == "2026-08-31"
    assert (
        info[ri.BANK_HASH]
        == bank_version(
            services.settings.question_bank, load_bank(services.settings)[0]
        ).content_hash
    )
    assert (
        info[ri.RUN_ID]
        == json.loads((book.parent / "run_summary.json").read_text())["run"]["run_id"]
    )
    assert ri.step2_mode(book) == mode
    # the readers of a Phase2 workbook
    status = phase2_status(services.settings, CITY)
    assert status.answers == book and status.ready, status.reason
    rows = cmp.read_step2(book, {"swb": "SWB"})
    assert isinstance(rows, dict)
    from asics_agent.workbook import read_citation_sheet

    cited, _ = read_citation_sheet(book, result["parastatals"])
    assert cited  # the Citation Sheet inside the Phase2 workbook still reads


def test_the_run_info_sheet_survives_a_recheck_style_load_and_save(run_steps, services, tmp_path):
    """recheck.py loads a workbook and saves it back; the extra sheet must come through and stay last."""
    run_steps("sources")
    path = sources_path(workspace_for(services.settings.outputs_dir, CITY), CITY)
    copy = tmp_path / "copy.xlsx"
    wb = load_workbook(path)
    wb.save(copy)
    assert ri.read_sheet(copy) == ri.read_sheet(path)
    assert load_workbook(copy).sheetnames[-1] == ri.SHEET


# -- the Compare workbook and the warnings --------------------------------------------------------------------------
def test_the_compare_summary_has_a_mode_row(tmp_path):
    comp = cmp.Comparison(CITY, modes=ri.modes_text("draft", "strict", "draft"))
    path = cmp.write_comparison(comp, tmp_path / "c.xlsx", min_rows=1)
    rows = {
        r[0].value: r[1].value for r in load_workbook(path)["Summary"].iter_rows() if r[0].value
    }
    assert rows["Mode"] == "Step 2: draft; Step 3: strict; setting now: draft"
    old = cmp.write_comparison(cmp.Comparison(CITY), tmp_path / "old.xlsx", min_rows=1)
    rows = {r[0].value: r[1].value for r in load_workbook(old)["Summary"].iter_rows() if r[0].value}
    assert rows["Mode"] == "unknown"


@pytest.fixture(scope="module")
def view_settings(practice):
    folder, base, _ = practice
    vs = category_settings(base, "parastatal")
    outputs = vs.outputs_dir / "practice"
    return dataclasses.replace(
        vs,
        outputs_dir=outputs,
        city_register=outputs / "practice_register.xlsx",
        scoring_dir=folder,
    )


@needs_calc
def test_step_3_records_the_mode_and_adds_no_sheet_to_the_ai_files(practice, view_settings):
    folder = practice[0]
    files = sorted((folder / "ai").glob("PARASTATAL_*_AI.xlsx"))
    assert len(files) == 3
    for path in files:
        info = fill.read_info(path)
        assert info["answer_mode"] == "strict" and info["law_cutoff"] == "2026-08-31"
        assert info["bank_version"]["content_hash"] and info["bank_version"]["version"]
        assert info["model"] and info["last_run_id"]
        assert (
            ri.SHEET not in load_workbook(path, read_only=True).sheetnames
        )  # the template is untouched
        assert ri.step3_mode(info) == "strict"


@needs_calc
def test_compare_warns_when_step_2_step_3_and_the_setting_differ(view_settings):
    ai = compare_run.ai_files(view_settings, compare_run.DRAFT)
    originals = {p: fill.read_info(p) for p in ai}
    try:
        quiet = compare_run.load_view(view_settings, CITY)
        assert not [n for n in quiet.notes if "mode" in n.lower() and "answer" in n.lower()]
        assert quiet.comparison.modes == "Step 2: strict; Step 3: strict; setting now: strict"
        # Step 3 made in draft mode, Step 2 and the setting strict
        for p, info in originals.items():
            fill.write_info(p, {**info, "answer_mode": "draft"})
        view = compare_run.load_view(view_settings, CITY)
        text = " ".join(view.notes)
        assert "Step 2 was run in strict mode and Step 3 in draft mode" in text
        assert (
            "The Step 3 scoring file was made in draft mode, but the setting now is strict" in text
        )
        assert view.comparison.modes == "Step 2: strict; Step 3: draft; setting now: strict"
        # an old file: the key is missing
        for p, info in originals.items():
            fill.write_info(p, {k: v for k, v in info.items() if k != "answer_mode"})
        view = compare_run.load_view(view_settings, CITY)
        assert view.comparison.modes == "Step 2: strict; Step 3: unknown; setting now: strict"
        assert any("unknown" in n for n in view.notes)
        # the sheets of one city made in different modes
        first, *rest = originals
        fill.write_info(first, {**originals[first], "answer_mode": "draft"})
        for p in rest:
            fill.write_info(p, {**originals[p], "answer_mode": "strict"})
        assert "different answer modes" in " ".join(
            compare_run.load_view(view_settings, CITY).notes
        )
    finally:
        for p, info in originals.items():
            fill.write_info(p, info)


def test_the_file_badge_and_warning_on_a_page():
    from streamlit.testing.v1 import AppTest

    def script():
        import streamlit as st

        import ui

        s = st.session_state["settings"]
        ui.answer_mode_badge(s)  # the setting
        ui.answer_mode_badge(s, "draft", "Step 2 answers")  # a file
        ui.answer_mode_badge(s, "unknown", "Step 3 scoring")  # an old file
        ui.mode_panel(s, "draft", "strict")

    settings = dataclasses.replace(
        category_settings(get_settings(), "parastatal"), answer_mode="strict"
    )
    at = AppTest.from_function(script, default_timeout=60)
    at.session_state["settings"] = settings
    at.run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Answer mode: strict" in text  # the setting
    assert "Step 2 answers: draft" in text and "Step 3 scoring: unknown" in text
    assert "Step 3 scoring: strict" in text
    warnings = [w.value for w in at.warning]
    assert any("Step 2 was run in draft mode and Step 3 in strict mode" in w for w in warnings)
    assert any(
        "The Step 2 answers file was made in draft mode, but the setting now is strict" in w
        for w in warnings
    )
    captions = " ".join(c.value for c in at.caption)
    assert "does not say which answer mode it was made in (unknown)" in captions  # the old file


def test_the_eval_runs_say_unknown_for_a_run_without_the_key(tmp_path):
    from asics_agent import eval_view

    for name, summary in (
        ("20261201-a", {"answer_mode": "draft"}),
        ("20261202-b", {}),
        ("20261203-c", None),
    ):
        d = tmp_path / "cities" / "Bengaluru" / "answers" / name
        d.mkdir(parents=True)
        (d / "ASICS_Parastatal_Bengaluru_Phase2.xlsx").write_bytes(b"")
        if summary is not None:
            (d / "run_summary.json").write_text(json.dumps(summary))
    runs = {r["id"]: r for r in eval_view.answers_runs(tmp_path, "Bengaluru")}
    assert runs["20261201-a"]["file_mode"] == "draft" and runs["20261201-a"]["mode"] == "draft"
    for old in ("20261202-b", "20261203-c"):
        assert runs[old]["file_mode"] == "unknown"  # shown as unknown ...
        assert (
            runs[old]["mode"] == "strict"
        )  # ... while the page still lists it under the strict column
