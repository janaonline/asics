# ruff: noqa: F811  (pytest fixtures imported from other test modules are used as arguments)
"""The 24 Nov 2026 update of the question bank and templates: what old work shows, how an old people's
file is recognised, the template-changed rule, and the "question changed" label. No model call."""

import pytest

from asics_agent import bank_version as bv
from asics_agent.bank_status import (
    changed_fields,
    context_for,
    is_substantive,
)
from asics_agent.categories import category_settings, load_bank
from asics_agent.config import get_settings
from asics_agent.question_bank import load_question_bank
from asics_agent.scoring import compare as cmp
from asics_agent.scoring import submissions
from asics_agent.scoring import template_fill as fill
from asics_agent.scoring.template_import import read_filled_template
from tests.refdata import ROOT, reference_templates
from tests.test_compare_human_ai import bank, build, by_key, human  # noqa: F401
from tests.test_human_submissions import CITY, UNIT, settings  # noqa: F401

ARCHIVE = ROOT / "scoring" / "2027" / "templates" / "archive" / "2026-11-26"
BANKS = ROOT / "data" / "question_banks" / "archive"


def earlier_template(section):
    path = ARCHIVE / f"Parastatal_{section}_Template.xlsx"
    if not path.exists():
        pytest.skip("the templates archived on 2026-11-26 are not in the repo")
    return path


def current_template(section):
    return next(p for p in reference_templates() if f"_{section}_" in p.name)


def earlier_bank():
    found = sorted(BANKS.rglob("*9d2acfb3*.xlsx"))
    if not found:
        pytest.skip("the bank archived on 2026-11-26 is not in the repo")
    return load_question_bank(found[0])[0]


# -- what changed, per question --------------------------------------------------------------------
def test_the_bank_knows_which_questions_changed_since_the_archived_one():
    ctx = context_for(category_settings(get_settings(), "parastatal"))
    changed = ctx.changed_for("9d2acfb3")  # the bank the people's scores were made against
    assert len(changed) == 35
    assert {"DPG 1a", "DPG 6", "DPG 4", "UPD 1a", "UPD 2a", "SC 6a", "SC 12a"} <= set(changed)
    assert (
        "UPD 1b" in changed and "DPG 1b" not in changed
    )  # 1b's methodology changed; DPG 1b did not
    assert is_substantive(changed["DPG 1a"]) and is_substantive(changed["DPG 6"])
    assert not is_substantive(changed["UPD 2a"])  # wording and applicability only
    assert changed["UPD 2a"] == ["question wording", "applicability"]
    substantive = sorted(c for c, f in changed.items() if is_substantive(f))
    assert substantive == sorted(
        [
            "UPD 1a",
            "UPD 1b",
            "UPD 3b",
            "UPD 6",
            "DPG 1a",
            "DPG 4",
            "DPG 5f",
            "DPG 5g",
            "DPG 6",
            "DPG 7",
            "DPG 7b",
            "SC 12a",
        ]
    )
    # the five new questions are new, not changed
    assert not [c for c in changed if c in {"DPG 4a", "DPG 4b", "DPG 4c", "DPG 4d", "DPG 4e"}]


def test_changed_fields_ignores_spacing_and_capitals():
    now, _ = load_bank(category_settings(get_settings(), "parastatal"))
    q = now["UPD 1b"]
    same = q.model_copy(update={"text": "  " + q.text.upper().replace(" ", "  ") + " "})
    assert changed_fields(q, same) == []


def test_the_earlier_bank_is_kept_and_has_the_old_numbers():
    old = earlier_bank()
    assert len(old) == 69 and sum(not q.is_rollup for q in old.values()) == 52
    assert (
        old["DPG 4"].max_score is None and not old["DPG 4"].children
    )  # a placeholder, scored on its own


# -- old work is marked, never refused -------------------------------------------------------------------
def test_work_made_with_the_earlier_bank_is_marked_as_made_with_an_earlier_version():
    now, _ = load_bank(category_settings(get_settings(), "parastatal"))
    current = bv.bank_version(get_settings().question_bank, now)
    old = earlier_bank()
    recorded = {
        "version": "Bengaluru_Parastatal_Pilot_NC19102026_1@2026-11-04#9d2acfb3",
        "content_hash": bv.content_hash(old),
    }
    note = bv.version_note(recorded, current)
    assert "made with an earlier question bank version" in note and "9d2acfb3" in note
    assert current.version in note and '"question changed"' in note
    assert bv.version_note(current.as_dict(), current) is None  # the current bank: no note


# -- Compare labels rows for questions that changed -----------------------------------------------------
@pytest.mark.parametrize(
    "code, why", [("DPG 1a", "methodology"), ("UPD 2a", "question wording, applicability")]
)
def test_compare_marks_a_changed_question_when_the_score_was_made_with_the_earlier_bank(
    tmp_path, bank, code, why
):  # noqa: F811
    s2 = [["BWSSB", code, "", "Answered", "x", 5, "A1", "High", "5", "", "", "", ""]]
    comp = build(
        tmp_path,
        bank,
        [human(code, "BWSSB", 5.0)],
        s2,
        [],
        extra_info={"changed": {code: why.split(", ")}, "stale_sides": {"human"}},
    )
    row = by_key(comp)[("BWSSB", code)]
    assert row.status == "question changed"
    assert any(
        "question changed in the current bank" in n and why.split(", ")[0] in n for n in row.notes
    )
    assert row.difference is None  # not compared


def test_compare_compares_a_changed_question_once_both_sides_were_made_with_the_new_bank(
    tmp_path, bank
):  # noqa: F811
    s2 = [["BWSSB", "DPG 1a", "", "Answered", "x", 5, "A1", "High", "5", "", "", "", ""]]
    comp = build(
        tmp_path,
        bank,
        [human("DPG 1a", "BWSSB", 5.0)],
        s2,
        [],
        extra_info={"changed": {"DPG 1a": ["methodology"]}, "stale_sides": set()},
    )
    assert by_key(comp)[("BWSSB", "DPG 1a")].status == "both"


def test_compare_does_not_flag_a_question_that_did_not_change(tmp_path, bank):  # noqa: F811  # noqa: F811
    s2 = [["BWSSB", "UPD 1b", "", "Answered", "x", 5, "A1", "High", "5", "", "", "", ""]]
    comp = build(
        tmp_path,
        bank,
        [human("UPD 1b", "BWSSB", 5.0)],
        s2,
        [],
        extra_info={"changed": {"DPG 1a": ["methodology"]}, "stale_sides": {"human", "step2"}},
    )
    assert by_key(comp)[("BWSSB", "UPD 1b")].status == "both"


def test_the_status_list_has_question_changed():
    assert "question changed" in cmp.STATUSES


# -- the people's upload preview knows both DPG sheets -----------------------------------------------------
def _old_dpg_file(tmp_path):
    path = tmp_path / "old_dpg.xlsx"
    ai = fill.AITemplate(path, earlier_template("DPG"))
    ai.ensure_unit(CITY, UNIT, "Water Supply Entity")
    spec = ai.specs["DPG 1b"]
    row = ai.ensure_row("DPG 1b", CITY, UNIT)
    ai.write("DPG 1b", row, {spec.score_column: 5})
    ai.wb.save(path)
    return path


def test_the_preview_recognises_an_old_dpg_file_and_says_what_changed(settings, tmp_path):  # noqa: F811
    path = _old_dpg_file(tmp_path)
    p = submissions.preview_file(settings, "DPG", path.name, path.read_bytes())
    assert p.can_save and not p.errors
    text = " ".join(p.warnings)
    assert "EARLIER version of the DPG template" in text
    assert "has DPG 4, which the current template no longer has" in text
    assert (
        "DPG 4a" in text and "DPG 4e" in text
    )  # the sheets the current template added (first eight listed)
    assert "kept in the submission but not merged" in text
    assert p.template.endswith("DPG_Template.xlsx")


def test_the_preview_of_a_file_made_with_the_current_dpg_template_is_clean(settings, tmp_path):  # noqa: F811
    path = tmp_path / "new_dpg.xlsx"
    ai = fill.AITemplate(path, current_template("DPG"))
    ai.ensure_unit(CITY, UNIT, "Water Supply Entity")
    spec = ai.specs["DPG 4a"]
    row = ai.ensure_row("DPG 4a", CITY, UNIT)
    ai.write("DPG 4a", row, {spec.score_column: 2})
    ai.wb.save(path)
    p = submissions.preview_file(settings, "DPG", path.name, path.read_bytes())
    assert p.can_save and not p.errors
    assert not [w for w in p.warnings if "EARLIER" in w or "no longer has" in w]


def test_an_old_dpg_file_does_not_pass_as_the_uod_or_sc_template(settings, tmp_path):  # noqa: F811
    path = _old_dpg_file(tmp_path)
    p = submissions.preview_file(settings, "UPD", path.name, path.read_bytes())
    assert not p.can_save and "This is the DPG template, but UPD is chosen" in p.errors[0]


# -- the template-changed rule -------------------------------------------------------------------------------
def test_an_ai_file_made_from_the_earlier_template_is_archived_and_a_new_one_started(tmp_path):
    old, new = earlier_template("DPG"), current_template("DPG")
    path = tmp_path / "ai" / "PARASTATAL_DPG_AI.xlsx"
    path.parent.mkdir()
    first = fill.AITemplate(path, old)
    first.ensure_unit("Testville", "TWB", "Water Supply Entity")
    for code, value in (("DPG 1b", 5), ("DPG 6", 10)):  # one unchanged question, one that changed
        spec = first.specs[code]
        first.write(code, first.ensure_row(code, "Testville", "TWB"), {spec.score_column: value})
    first.wb.save(path)
    fill.write_info(path, {"template_sha256": fill.template_hash(old), "section": "DPG"})

    from asics_agent.scoring import template_scoring as ts

    ai, notes = fill.open_ai_template(
        path, new, carry_over=lambda a, o: ts.carry_over(a, o, frozenset({"DPG 6"}))
    )
    kept = sorted((path.parent / "archive").rglob("PARASTATAL_DPG_AI.xlsx"))
    assert len(kept) == 1 and kept[0].parent.name.endswith("_earlier_template")
    assert (kept[0].parent / "PARASTATAL_DPG_AI.ai_info.json").exists()
    assert any(
        "the old file was kept as" in n and "started from the new template" in n for n in notes
    )
    assert "DPG 4a" in ai.specs and "DPG 4" not in ai.specs  # a new file, from the new template
    # unchanged work moved over; the changed question's work stays in the archive, for Step 3 to redo
    assert (
        ai.wb["DPG 1b"]
        .cell(ai.row_of("DPG 1b", "Testville", "TWB"), ai.specs["DPG 1b"].score_column)
        .value
        == 5
    )
    assert ai.row_of("DPG 6", "Testville", "TWB") is None
    assert any("left for the next Step 3" in n for n in notes)
    # the archived file stays readable by the eval, Compare and the Scores page
    read = read_filled_template(kept[0], "AI")
    assert {(r.code, r.score) for r in read.rows if r.score is not None} == {
        ("DPG 1b", 5),
        ("DPG 6", 10),
    }


def test_a_file_made_from_the_current_template_is_left_alone(tmp_path):
    new = current_template("DPG")
    path = tmp_path / "PARASTATAL_DPG_AI.xlsx"
    fill.AITemplate(path, new).wb.save(path)
    fill.write_info(path, {"template_sha256": fill.template_hash(new)})
    _, notes = fill.open_ai_template(path, new)
    assert notes == [] and not (tmp_path / "archive").exists()


def test_archive_prior_never_overwrites_an_archived_file(tmp_path):
    path = tmp_path / "x.xlsx"
    path.write_bytes(b"one")
    a = fill.archive_prior(path, [], "2026-11-26")
    path.write_bytes(b"two")
    b = fill.archive_prior(path, [], "2026-11-26")
    assert a != b and a.read_bytes() == b"one" and b.read_bytes() == b"two"
