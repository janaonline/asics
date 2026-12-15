"""scripts/build_eval_set.py: reading the links people cited, and the committed eval set. No network."""

import importlib.util
from collections import Counter

import pytest
import yaml

from asics_agent.config import PROJECT_ROOT


@pytest.fixture(scope="module")
def build():
    spec = importlib.util.spec_from_file_location(
        "build_eval_set", PROJECT_ROOT / "scripts" / "build_eval_set.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_link_ending_in_a_bracket_keeps_it(build):
    cell = "https://dpal.example.in/storage/acts/12%20of%201976%20(E).pdf"
    assert build.extract_urls(cell) == [cell]


def test_a_bracket_that_only_wraps_the_link_is_dropped(build):
    assert build.extract_urls("(see https://x.org/a) and more") == ["https://x.org/a"]
    assert build.extract_urls("https://x.org/a).") == ["https://x.org/a"]


def test_a_balanced_bracket_inside_the_link_and_at_its_end_stays(build):
    assert build.extract_urls("https://b.in/#googtrans(en|en)") == [
        "https://b.in/#googtrans(en|en)"
    ]


def test_punctuation_after_a_link_is_not_part_of_it_and_repeats_are_dropped(build):
    cell = "https://x.org/a, https://x.org/b; https://x.org/a. See https://x.org/c."
    assert build.extract_urls(cell) == ["https://x.org/a", "https://x.org/b", "https://x.org/c"]
    assert build.extract_urls("") == [] and build.extract_urls(None) == []


def test_the_committed_eval_set_keeps_its_bracketed_links_and_a_balanced_split():
    data = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text())
    rows = data["rows"]
    assert len(rows) == 201 and data["seed"] == "asics-eval-2026-11"
    links = {u for r in rows for u in r["human_sources"]}
    assert any(u.endswith("(E).pdf") for u in links)
    assert not any(u.count("(") > u.count(")") for u in links)  # no link cut inside its brackets
    split = Counter(r["split"] for r in rows)
    assert split == {"dev": 102, "test": 99}


# -- 24 Nov 2026: which rows answered a question that has since changed -------------------------------------
def test_the_eval_set_marks_the_rows_whose_question_changed_and_keeps_rows_and_splits():
    rows = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text())["rows"]
    assert len(rows) == 201 and Counter(r["split"] for r in rows) == {"dev": 102, "test": 99}
    changed = [r for r in rows if r["methodology_changed"]]
    assert len(changed) == 86 and len(rows) - len(changed) == 115
    assert Counter(r["change_kind"] for r in changed) == {"substantive": 34, "wording": 52}
    by_question = {r["question"]: r for r in rows}
    assert (
        "DPG 1a" not in by_question
    )  # scenario D: people did not score it (calculated); no human score yet
    assert by_question["DPG 6"]["change_kind"] == "substantive"  # Part A and Part B
    assert by_question["UPD 2a"]["change_kind"] == "wording"  # "Water supply board"
    assert (
        not by_question["DPG 1b"]["methodology_changed"]
        and by_question["DPG 1b"]["change_kind"] == ""
    )
    # DPG 4a to 4e have no human score yet: not in the set
    assert not [r for r in rows if r["question"].startswith("DPG 4")]


def test_annotate_changes_only_adds_the_columns(build):
    rows = [{"question": "A 1", "split": "dev"}, {"question": "A 2", "split": "test"}]
    out = build.annotate([dict(r) for r in rows], {"A 2": ["methodology"]})
    assert out[0]["methodology_changed"] is False and out[0]["change_kind"] == ""
    assert out[1]["methodology_changed"] is True and out[1]["change_kind"] == "substantive"
    assert [(r["question"], r["split"]) for r in out] == [("A 1", "dev"), ("A 2", "test")]
    out = build.annotate([{"question": "A 3", "split": "dev"}], {"A 3": ["question wording"]})
    assert out[0]["change_kind"] == "wording"


# -- the report: archived files, banks and the history ------------------------------------------------------
@pytest.fixture(scope="module")
def report():
    spec = importlib.util.spec_from_file_location(
        "eval_report", PROJECT_ROOT / "scripts" / "eval_report.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_report_leaves_out_the_changed_rows_on_request(report):
    rows = [
        {"question": "A", "methodology_changed": True},
        {"question": "B", "methodology_changed": False},
        {"question": "C"},
    ]
    assert [r["question"] for r in report.unchanged(rows)] == ["B", "C"]


def test_the_report_reads_the_files_kept_by_the_template_changed_rule(report, tmp_path):
    from types import SimpleNamespace

    ai, merged = tmp_path / "ai", tmp_path / "merged"
    for folder, names in (
        (ai, ["PARASTATAL_DPG_AI.xlsx"]),
        (merged, ["PARASTATAL_DPG_human.xlsx"]),
    ):
        for day in ("2026-11-20_earlier_template", "2026-11-26_earlier_template"):
            (folder / "archive" / day).mkdir(parents=True)
            for n in names:
                (folder / "archive" / day / n).write_bytes(b"x")
        (folder / "archive" / "2026-11-26_earlier_template" / "~$lock.xlsx").write_bytes(b"x")
    found_ai, found_merged = report.archived_files(SimpleNamespace(scoring_dir=tmp_path))
    assert [p.parent.name for p in found_ai] == [
        "2026-11-26_earlier_template"
    ]  # the newest, no lock files
    assert [p.name for p in found_merged] == ["PARASTATAL_DPG_human.xlsx"]
    assert report.archived_files(SimpleNamespace(scoring_dir=tmp_path / "none")) == ([], [])


def test_step_2_answers_match_a_question_in_either_spelling(report):
    assert report._squash("SC-4a") == report._squash("SC 4a") == report._squash("SC - 4a") == "SC4A"


def test_recording_a_run_never_changes_the_baseline_rows_and_adds_a_bank_column(
    report, tmp_path, monkeypatch
):
    from openpyxl import Workbook, load_workbook

    history = tmp_path / "ASICS_2027_AI_Evals.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Runs"
    ws.append(report.HISTORY_COLUMNS[:-1])  # a history made before the bank column existed
    ws.append(
        [
            "2026-11-25",
            "baseline",
            "abc1234",
            "fp",
            "bank v1 version",
            "m",
            "none",
            "both",
            201,
            "29 of 201",
            "25 of 29",
            0,
            "38 of 201",
            "27 of 38",
            0,
            "77 of 106",
            1.0,
            2.0,
        ]
    )
    wb.save(history)
    monkeypatch.setattr(report, "HISTORY", history)
    summary = {
        "both": {
            "step2": {"human_scored": 201, "coverage": "c", "agreement": "a", "false_zeros": 0},
            "step3": {"coverage": "c3", "agreement": "a3", "false_zeros": 0},
            "acquisition": {"captured": "x of y"},
        }
    }
    from asics_agent.categories import category_settings, load_bank
    from asics_agent.config import get_settings

    settings = category_settings(get_settings(), "parastatal")
    data = {"settings": settings, "bank": load_bank(settings)[0]}
    report.record("26 Nov", summary, data, [], "bank v2")
    rows = list(load_workbook(history)["Runs"].iter_rows(values_only=True))
    assert rows[0][-2:] == ("Question bank", "Mode")  # new columns are added at the end
    assert rows[1][:18] == (
        "2026-11-25",
        "baseline",
        "abc1234",
        "fp",
        "bank v1 version",
        "m",
        "none",
        "both",
        201,
        "29 of 201",
        "25 of 29",
        0,
        "38 of 201",
        "27 of 38",
        0,
        "77 of 106",
        1.0,
        2.0,
    )
    assert rows[1][-2:] in ((None, None), ("", ""))  # the baseline row is as it was
    assert rows[2][1] == "26 Nov" and rows[2][-2] == "bank v2" and len(rows) == 3
    assert rows[2][-1] == "unknown"  # no mode known for this record: never "strict"
