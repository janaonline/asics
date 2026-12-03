"""The scores a typed-points question may take, read from the templates (not written by hand)."""

import csv
import warnings
from pathlib import Path

import pytest
from openpyxl import load_workbook

from asics_agent.scoring.score_levels import score_levels
from asics_agent.scoring.template_import import read_structures
from tests.refdata import ROOT, reference_templates


def typed_points():
    out = {}
    for path in reference_templates():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            specs = read_structures(load_workbook(path))
        for code, s in specs.items():
            if not (s.score_is_formula or s.inputs) and s.max_score is not None:
                out[code] = (
                    s,
                    score_levels(s.details.get("Detailed Methodology", ""), s.max_score),
                )
    return out


def test_every_typed_points_question_is_classified():
    rules = typed_points()
    assert (
        len(rules) == 47
    )  # UPD 14, SC 12, DPG 21 (24 Nov 2026: DPG 4a to 4e added, DPG 4 is a roll-up)
    kinds = {
        k: sorted(c for c, (_, r) in rules.items() if r.kind == k)
        for k in ("levels", "free", "mismatch")
    }
    assert (len(kinds["levels"]), len(kinds["free"]), len(kinds["mismatch"])) == (37, 5, 5)
    # parts that add up to the Max Score (Part A 0.625 + Part B 0.625 = 1.25) have fixed totals
    assert kinds["free"] == sorted(
        ["DPG 5g", "UPD 3a", "UPD 3b", "UPD 4a", "UPD 4b"]
    )
    # the methodology lists 5 / 2.5 / 0 but the Max Score is 2: never guessed
    assert kinds["mismatch"] == ["DPG 4a", "DPG 4b", "DPG 4c", "DPG 4d", "DPG 4e"]


@pytest.mark.parametrize(
    "code, allowed",
    [
        ("UPD 1a", (5, 2.5, 0)),
        ("UPD 1b", (5, 0)),
        ("UPD 2a", (2.5, 1.25, 0)),
        ("SC 4a", (5, 2.5, 0)),
        ("SC 9", (10, 0)),
        ("DPG 6", (10, 5, 0)),  # Part A 5 + Part B 5: a total of 0, 5 or 10
        ("DPG 5a", (1.25, 0.625, 0)),  # Part A 0.625 + Part B 0.625
        ("DPG 8a", (5, 2.5, 1.25, 0)),
    ],
)
def test_the_allowed_levels_of_fixed_level_questions(code, allowed):
    spec, rule = typed_points()[code]
    assert rule.kind == "levels" and rule.levels == allowed
    assert rule.allows(allowed[0]) and not rule.allows(allowed[0] + 0.37)


def test_dpg_6_has_two_parts_that_add_up_to_its_max_score():
    spec, rule = typed_points()["DPG 6"]
    assert rule.parts and spec.max_score == 10 and rule.listed == (0.0, 5.0)
    assert rule.allows(10) and rule.allows(5) and rule.allows(0)
    assert not rule.allows(3) and not rule.allows(7.5)


def test_why_the_free_ones_are_free():
    rules = typed_points()
    assert (
        "parts are added up" in rules["DPG 5g"][1].basis
    )  # three items of 0.208, not fixed totals
    # DPG 7b and 7c list 3 against a Max Score of 3.33: within 12%, so the top level is the Max Score
    assert "treated as the Max Score" in rules["DPG 7c"][1].basis
    assert "treated as the Max Score" in rules["DPG 7b"][1].basis
    assert rules["DPG 7c"][1].kind == "levels" and rules["DPG 7c"][1].allows(3.33)
    assert rules["DPG 7c"][1].normalise(3.0) == 3.33 and not rules["DPG 7c"][1].allows(1.0)
    assert "parts are added up" in rules["UPD 3a"][1].basis
    free = rules["UPD 3a"][1]
    assert free.allows(3.75) and free.allows(0.1)  # no level check; the range check is elsewhere


def test_a_scale_mismatch_is_not_guessed_and_the_setting_scales_the_levels():
    spec, rule = typed_points()["DPG 4a"]
    assert spec.max_score == 2 and rule.mismatch and rule.listed == (0.0, 2.5, 5.0)
    assert rule.allows(0) and not rule.allows(5) and not rule.allows(2.5) and not rule.allows(2)
    scaled = score_levels(spec.details["Detailed Methodology"], 2, scale_to_max=True)
    assert scaled.kind == "levels" and scaled.scaled and scaled.levels == (2, 1, 0)
    assert scaled.allows(2) and scaled.allows(1) and scaled.allows(0) and not scaled.allows(5)
    assert (
        "scale mismatch" in rule.describe() and "scaled from the methodology's" in scaled.describe()
    )
    # the same rule for any question, not only DPG 4a to 4e
    assert score_levels("10 — a\n2.5 — b\n0 — c", 5).mismatch
    assert score_levels("10 — a\n2.5 — b\n0 — c", 5, True).levels == (5, 1.25, 0)


def test_the_rule_on_made_up_methodology_text():
    assert score_levels("Score 10 if yes.\nScore 0 if no.", 10).levels == (10, 0)
    assert score_levels("Score 10, if yes.\nScore 0, if no.", 10).levels == (10, 0)  # comma
    assert score_levels("Score 5 if a.\nScore 2.5 if b.", 5).kind == "free"  # no 0 level
    assert score_levels("nothing to read", 5).kind == "free"
    assert score_levels("10 — a\n7.5 — b\n0 — c", 5).kind == "mismatch"  # levels above the cell
    assert score_levels("10 — a\n2.5 — b\n0 — c", 5).levels == (
        2.5,
        0,
    )  # only what fits; nothing guessed
    parts = "Part A: x — 5\nScore 5: yes\nScore 0: no\nPart B: y — 5\nScore 5: yes\nScore 0: no"
    assert score_levels(parts, 10).levels == (10, 5, 0)
    assert score_levels(parts, 8).kind == "free"  # the parts do not add up to the Max Score


def test_the_coverage_csv_has_the_score_levels_column():
    rows = list(csv.DictReader(Path(ROOT / "docs" / "AI_COVERAGE.csv").open(encoding="utf-8")))
    by = {r["question_code"]: r for r in rows}
    assert len(rows) == 56 and "score_levels" in rows[0] and "DPG 4" not in by
    rules = typed_points()
    from asics_agent.categories import category_settings
    from asics_agent.config import get_settings
    from asics_agent.scoring.score_levels import scale_for

    settings = category_settings(get_settings(), "parastatal")
    for code, (spec, rule) in rules.items():
        # the CSV shows the rule the app uses: the levels scaled for the questions the category lists
        used = score_levels(
            spec.details.get("Detailed Methodology", ""),
            spec.max_score,
            scale_for(settings, code),
            code,
        )
        assert by[code]["score_levels"] == used.describe(), code
    assert by["UPD 1a"]["score_levels"] == "5 | 2.5 | 0"
    assert by["DPG 4a"]["score_levels"].startswith(
        "2 | 1 | 0"
    )  # scaled for DPG 4a to 4e (the team, Dec 2026)
    assert (
        by["DPG 4a"]["ai_coverage"] == "AI fills all"
    )  # scaled to 2 / 1 / 0, so a typed score fits
    assert "D" in by["DPG 1a"]["allowed_options"].split(": ")[1].split(" | ")[0]  # scenario D
    assert by["SC 3"]["score_levels"] == ""  # calculated by the template, not typed
