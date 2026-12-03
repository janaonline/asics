"""The Reviews and Eval pages and the answer-mode badge, clicked through headlessly (Streamlit's AppTest).
Fixtures only: nothing under outputs/ is touched."""

import dataclasses
import json

import pytest
from streamlit.testing.v1 import AppTest

from asics_agent import draft_mode as dm
from asics_agent import eval_view
from asics_agent import review_queue as rq
from asics_agent.categories import category_settings
from asics_agent.config import get_settings
from tests.test_reviews import DECISIONS, _workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def reviews_script():
    import streamlit as st

    import reviews_page

    reviews_page.render(st.session_state["settings"], None)


def eval_script():
    import streamlit as st

    import eval_page

    eval_page.render(st.session_state["settings"], None)


def badge_script():
    import streamlit as st

    import ui

    ui.answer_mode_badge(st.session_state["settings"])


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(
        category_settings(get_settings(), "parastatal"),
        outputs_dir=tmp_path / "outputs" / "Parastatal",
        outputs_root=tmp_path / "outputs",
        scoring_dir=tmp_path / "scoring",
    )


def _app(script, settings):
    at = AppTest.from_function(script, default_timeout=120)
    at.session_state["settings"] = settings
    return at.run()


# -- the badge -------------------------------------------------------------------------------------------------
def test_the_badge_says_draft_or_strict(settings):
    draft = _app(badge_script, dataclasses.replace(settings, answer_mode="draft"))
    assert not draft.exception and any("Answer mode: draft" in m.value for m in draft.markdown)
    strict = _app(badge_script, dataclasses.replace(settings, answer_mode="strict"))
    assert any("Answer mode: strict" in m.value for m in strict.markdown)


def test_the_app_shows_the_badge_on_step_2_step_3_and_scores_and_has_the_two_new_pages():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "app.py").read_text()
    for page in ("step2_page", "step3_page", "scores_page"):
        body = text[text.index(f"def {page}():") :].split("\ndef ", 1)[0]
        assert "answer_mode_badge(settings)" in body, page
    assert 'PAGES["reviews"]' in text and 'PAGES["eval"]' in text


# -- the Reviews page --------------------------------------------------------------------------------------------
def test_upload_summary_import_and_a_second_import_adds_nothing(settings, tmp_path):
    book = _workbook(tmp_path / "Reviewed.xlsx", DECISIONS)
    at = _app(reviews_script, settings)
    assert not at.exception
    at.file_uploader(key="reviews_upload").set_value([(book.name, book.read_bytes(), XLSX)]).run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert (
        metrics["Rows in the queue"] == "4" and metrics["Agree"] == "1" and metrics["Change"] == "1"
    )
    assert metrics["Disagree"] == "1" and metrics["No decision"] == "1"
    assert any("no Reviewer Score" in w.value for w in at.warning)  # the Disagree with no score
    assert not rq.reviews_path(settings.outputs_root).exists()  # nothing is saved until Import
    at.button(key="reviews_import").click().run()
    assert not at.exception, at.exception
    assert any("3 new" in s.value for s in at.success)
    path = rq.reviews_path(settings.outputs_root)
    assert len(path.read_text().splitlines()) == 3
    at.button(key="reviews_import").click().run()
    assert any("3 already saved" in s.value for s in at.success)
    assert len(path.read_text().splitlines()) == 3  # no duplicates
    records = {r["question"]: r for r in map(json.loads, path.read_text().splitlines())}
    assert (
        records["UPD 2"]["label"] == "Disagree, no score"
        and records["UPD 2"]["draft_score"] is None
    )


def test_a_workbook_without_a_review_queue_says_so(settings, tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "Other"
    path = tmp_path / "plain.xlsx"
    wb.save(path)
    at = _app(reviews_script, settings)
    at.file_uploader(key="reviews_upload").set_value([(path.name, path.read_bytes(), XLSX)]).run()
    assert not at.exception and any("no Review Queue" in w.value for w in at.warning)
    assert "reviews_import" not in [b.key for b in at.button]  # nothing to import


def test_the_page_explains_how_rows_are_labelled(settings):
    at = _app(reviews_script, settings)
    text = " ".join(e.label for e in at.expander)
    assert "How rows are labelled" in text
    assert any("Draft only" in m.value for m in at.markdown)


# -- the Eval page -----------------------------------------------------------------------------------------------
def _run(root, city, name, mode):
    d = root / "cities" / city / "answers" / name
    d.mkdir(parents=True)
    (d / "ASICS_x_Phase2.xlsx").write_bytes(b"x")
    summary = {"run": {"run_id": name}}
    if mode:
        summary["answer_mode"] = mode
    (d / "run_summary.json").write_text(json.dumps(summary))
    return d


def test_a_run_without_the_key_is_strict_and_runs_are_listed_newest_first(tmp_path):
    root = tmp_path / "Parastatal"
    _run(root, "Bengaluru", "20261125-075942-d140", None)
    _run(root, "Bengaluru", "20261203-140004-55bb", "draft")
    runs = eval_view.answers_runs(root, "Bengaluru")
    assert [(r["id"], r["mode"]) for r in runs] == [
        ("20261203-140004-55bb", "draft"),
        ("20261125-075942-d140", "strict"),
    ]
    assert eval_view.latest_run(runs, "strict")["id"] == "20261125-075942-d140"
    assert eval_view.run_mode(tmp_path / "nowhere") == "strict"


def test_the_saved_ai_files_are_grouped_by_the_date_they_were_made(tmp_path):
    hist = tmp_path / "ai" / "history"
    hist.mkdir(parents=True)
    for n in (
        "PARASTATAL_UPD_AI_20261125-082401.xlsx",
        "PARASTATAL_SC_AI_20261125-082403.xlsx",
        "PARASTATAL_UPD_AI_20261120-162801.xlsx",
        "UPD_ai_20261120-162801.xlsx",
    ):
        (hist / n).write_bytes(b"x")
    sets = eval_view.history_sets(tmp_path, "PARASTATAL")
    assert (
        list(sets) == ["20261125", "20261120"]
        and len(sets["20261125"]) == 2
        and len(sets["20261120"]) == 1
    )


def test_the_eval_page_shows_strict_and_draft_side_by_side_and_runs_the_report_on_a_button(
    settings, monkeypatch, tmp_path
):
    root = settings.outputs_dir
    _run(root, "Bengaluru", "20261125-075942-d140", None)
    _run(root, "Bengaluru", "20261203-140004-55bb", "draft")
    from asics_agent import draft_eval

    items = [
        draft_eval.Item(
            city="Bengaluru", section="UPD", step="Step 2", golden=5, score=5, level="High"
        ),
        draft_eval.Item(
            city="Bengaluru",
            section="DPG",
            step="Step 2",
            golden=0,
            score=2.5,
            level="Needs confirmation",
        ),
    ]
    table = draft_eval.table(items)
    called = {}

    def fake_compute(settings, **kw):
        called.update(kw)
        return {
            "strict": {
                "Step 2": draft_eval.table(
                    [
                        draft_eval.Item(
                            city="Bengaluru", section="UPD", step="Step 2", golden=5, score=None
                        )
                    ]
                )
            },
            "draft": {"Step 2": table, "Step 3": table},
            "excel": tmp_path / "eval_results.xlsx",
            "rows": 2,
        }

    monkeypatch.setattr(eval_view, "compute", fake_compute)
    at = _app(eval_script, settings)
    assert not at.exception, at.exception
    assert {s.key for s in at.selectbox} >= {"eval_strict_Bengaluru", "eval_draft_Bengaluru"}
    assert not called  # nothing runs until the button
    at.button(key="eval_run").click().run()
    assert not at.exception, at.exception
    assert (
        called["strict_runs"]["Bengaluru"]["mode"] == "strict"
        and called["draft_runs"]["Bengaluru"]["mode"] == "draft"
    )
    assert (
        called["write_to"].name.startswith("eval_results_")
        and called["write_to"].parent.name == "evals"
    )
    assert any("Done" in s.value for s in at.success)
    frames = [d.value for d in at.dataframe]
    assert len(frames) >= 3  # strict Step 2, draft Step 2, draft Step 3
    cols = set(frames[0].columns)
    assert {
        "Coverage",
        "Agreement",
        "False zeros",
        "Average error",
        "Share to check",
        "Level",
        "Group",
    } <= cols
    groups = set(frames[1]["Level"])
    assert {
        "Overall",
        "Confidence",
        "City",
        "Section",
        "Step",
    } <= groups  # by confidence, city, section and step


def test_the_eval_numbers_include_the_average_error():
    from asics_agent import draft_eval

    m = draft_eval.metrics(
        [
            draft_eval.Item(
                city="A", section="UPD", step="Step 2", golden=5, score=2.5, level="Medium"
            ),
            draft_eval.Item(
                city="A", section="UPD", step="Step 2", golden=0, score=0.0, level="High"
            ),
            draft_eval.Item(city="A", section="UPD", step="Step 2", golden=1, score=None, level=""),
        ]
    )
    assert (
        m["mean_abs"] == 1.25 and m["mean_signed"] == -1.25
    )  # over the rows the AI scored: (-2.5 and 0)
    assert draft_eval.metrics([])["mean_abs"] is None


def test_the_levels_are_the_three_labels():
    assert set(dm.LEVELS) == {"High", "Medium", "Needs confirmation"}
