"""scripts/update_methodology.py and the builder's methodology-sheet mode: the five-file update, its dry run, its
gate, and the stale-sheet warning. No model call; nothing is written outside tmp (the dry run writes nothing)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

from tests.refdata import METHODOLOGY_SHEET, ROOT, methodology_workbook, reference_templates

sys.path.insert(0, str(ROOT / "scripts"))
import build_question_bank as builder  # noqa: E402
import update_methodology as um  # noqa: E402


@pytest.fixture
def folder(tmp_path):
    """A folder like the team's: the five files, plus a lock file that must be ignored."""
    out = tmp_path / "updatedFiles"
    out.mkdir()
    shutil.copy(methodology_workbook(), out / "Parastatal_Questions Methodology NC24112026.xlsx")
    for path in reference_templates():
        shutil.copy(path, out / path.name)
    shutil.copy(ROOT / "docs" / "reference" / "Parastatal_Consolidated_Scoring.xlsx", out)
    (out / "~$Parastatal_DPG_Template.xlsx").write_bytes(b"lock")
    return out


def test_the_five_files_are_found_by_name_and_lock_files_are_ignored(folder):
    files = um.find_files(folder)
    assert sorted(files) == sorted(["methodology", *um.TEMPLATE_NAMES, um.CONSOLIDATED])
    assert files["methodology"].name == "Parastatal_Questions Methodology NC24112026.xlsx"
    assert not [p for p in files.values() if p.name.startswith("~$")]
    assert um.verify(files) == []


def test_a_missing_or_unreadable_file_is_named_and_stops_the_update(folder, capsys):
    (folder / "Parastatal_SC_Template.xlsx").write_bytes(b"not a workbook")
    (folder / um.CONSOLIDATED).unlink()
    problems = um.verify(um.find_files(folder))
    text = " ".join(problems)
    assert "Parastatal_SC_Template.xlsx: cannot be opened" in text
    assert f"{um.CONSOLIDATED}: not found in the folder" in text
    assert um.main(["--from", str(folder), "--dry-run"]) == 1
    assert "stopped: a file is missing or cannot be opened" in capsys.readouterr().out


def test_the_methodology_date_comes_from_the_file_name(folder):
    files = um.find_files(folder)
    assert um.methodology_date(files, "x") == "2026-11-24"
    other = {"methodology": Path("Parastatal Methodology draft.xlsx")}
    assert um.methodology_date(other, "2026-12-01") == "2026-12-01"


def _state():
    out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    return out.stdout, {
        p: p.read_bytes() for p in (um.BANK, *um.TEMPLATES.glob("Parastatal_*_Template.xlsx"))
    }


def test_the_dry_run_writes_and_moves_nothing(folder, capsys):
    before = _state()
    code = um.main(["--from", str(folder), "--dry-run", "--stage", "bank"])
    out = capsys.readouterr().out
    assert (
        code == 0 and "Dry run: nothing written" in out and "(dry run: nothing is written)" in out
    )
    assert "git mv scoring/2027/templates/Parastatal_DPG_Template.xlsx" in out
    assert _state() == before  # no file moved, copied or rewritten
    assert not (um.TEMPLATES / "archive" / "2099-01-01").exists()


def test_the_builder_warns_about_stale_section_sheets_with_the_number_of_differences(capsys):
    builder.main(
        [str(methodology_workbook()), "--methodology-sheet", METHODOLOGY_SHEET, "--dry-run"]
    )
    out = capsys.readouterr().out
    assert "WARNING: section sheets next to the methodology sheet:" in out
    assert "field difference(s) in all" in out
    assert 'Sheet "DPG" next to "Parastatal Methodology (DNU)" is STALE' in out
    assert "Template comparison: 0 real difference(s)" in out  # the bank agrees with the templates


def test_the_gate_passes_when_bank_and_templates_agree():
    assert um.check_bank_against_templates() == 0


def test_the_gate_stops_the_update_when_a_template_says_something_else(
    tmp_path, monkeypatch, capsys
):
    for path in reference_templates():
        shutil.copy(path, tmp_path / path.name)
    wb = load_workbook(tmp_path / "Parastatal_DPG_Template.xlsx")
    ws = wb["DPG 1b"]
    label = next(r for r in range(1, 12) if ws.cell(r, 1).value == "Detailed Methodology")
    ws.cell(label, 2).value = "A different rule that the bank does not have."
    wb.save(tmp_path / "Parastatal_DPG_Template.xlsx")
    monkeypatch.setattr(um, "TEMPLATES", tmp_path)
    assert um.check_bank_against_templates() == 2
    out = capsys.readouterr().out
    assert "DIFFERENCE" in out and "DPG 1b" in out and "STOP" in out
