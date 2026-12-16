"""The rebuilt Eval page: runs, the three sections and the page itself. Free: temp folders and made-up data; the
saved baseline is only COPIED (never read in place) and the test is skipped when it is not on this machine."""

import dataclasses
import json
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from openpyxl import Workbook
from streamlit.testing.v1 import AppTest

from asics_agent import eval_answers as ea
from asics_agent import eval_runs, eval_view
from asics_agent.categories import category_settings
from asics_agent.config import PROJECT_ROOT, get_settings
from tests.test_review_followups import _source

BASELINE = Path.home() / "asics_clean_run_baseline_15dec"


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(
        category_settings(get_settings(), "parastatal"),
        outputs_dir=tmp_path / "outputs" / "Parastatal",
        outputs_root=tmp_path / "outputs",
        scoring_dir=tmp_path / "scoring",
    )


def city_dir(root: Path, city="Bengaluru", *, summary=None, answers=()):
    d = root / "cities" / city
    d.mkdir(parents=True)
    (d / f"ASICS_{city}_Sources.xlsx").write_bytes(b"x")
    if summary is not None:
        (d / "sources_summary.json").write_text(json.dumps(summary))
    for name, mode in answers:
        a = d / "answers" / name
        a.mkdir(parents=True)
        (a / "ASICS_x_Phase2.xlsx").write_bytes(b"x")
        body = {"run": {"run_id": name}, **({"answer_mode": mode} if mode else {})}
        (a / "run_summary.json").write_text(json.dumps(body))
    return d


# -- runs and plain names ------------------------------------------------------------------------------------------
def test_runs_have_plain_names_with_date_mode_and_normal_or_clean(settings, tmp_path):
    city_dir(
        settings.outputs_dir,
        summary={"ignore_team_links": False},
        answers=[("20261125-075942-d140", None), ("20261203-140004-55bb", "draft"), ("20261210-090000-aaaa", "strict")],
    )
    runs = eval_runs.list_runs(settings, "Bengaluru", baseline=None)
    assert [r.label for r in runs] == [
        "10 Dec 2026 09:00 · Strict · normal run",
        "03 Dec 2026 14:00 · Default · normal run",
        "25 Nov 2026 07:59 · older run, mode not recorded · normal run",
    ]
    assert [r.mode for r in runs] == ["strict", "draft", "unknown"]  # the stored word stays "draft"


def test_a_clean_test_run_folder_is_found_and_marked_clean(settings):
    folder = settings.outputs_root / "_eval_runs" / "bengaluru_20261215-101500"
    city_dir(
        folder / "Parastatal",
        summary={"ignore_team_links": True, "answer_mode": "draft", "run": {"run_id": "20261215-101500-ab12"}},
    )
    (run,) = eval_runs.list_runs(settings, "Bengaluru", baseline=None)
    assert run.kind == "clean" and run.clean is True and not run.has_step2
    assert run.label == "15 Dec 2026 10:15 · Default · clean test run · Step 1 only"


def test_the_baseline_is_a_run_and_a_clean_run_folder_is_not_in_the_live_listing(settings, tmp_path):
    base = tmp_path / "baseline"
    city_dir(
        base / "Parastatal",
        summary={"ignore_team_links": True, "answer_mode": "draft", "run": {"run_id": "20261215-183745-f428"}},
    )
    runs = eval_runs.list_runs(settings, "Bengaluru", baseline=base)
    assert [r.kind for r in runs] == ["baseline"]
    assert runs[0].label.startswith("Saved baseline · 15 Dec 2026 18:37 · Default · clean test run")
    # nothing under _eval_runs is a live run (Step 2 and the normal pages read outputs_dir/cities only)
    city_dir(settings.outputs_root / "_eval_runs" / "bengaluru_20261215-101500" / "Parastatal", summary={})
    assert [r.kind for r in eval_runs.list_runs(settings, "Bengaluru", baseline=None)] == ["clean"]
    assert not (settings.outputs_dir / "cities").exists()


# -- section 1: citations --------------------------------------------------------------------------------------------
ROWS = [
    {"city": "City", "parastatal": "AAA", "question": "UPD 1a", "section": "UPD", "split": "dev", "human_score": 5.0,
     "human_sources": ["https://x.gov.in/a", "https://x.gov.in/b.pdf", "https://x.gov.in/lost"]},
    {"city": "City", "parastatal": "AAA", "question": "UPD 1b", "section": "UPD", "split": "test", "human_score": 2.5,
     "human_sources": ["https://x.gov.in/a", "https://x.gov.in/news/c"]},
]  # fmt: skip


def rd_with(cits, step2=None):
    return NS(citations=cits, parastatals={}, step2=step2 or {}, team_rows=0)


def test_citation_match_types_and_the_headline_twice():
    cits = [
        _source("AAA-01", "https://x.gov.in/a"),  # the app's own row, same address
        _source("AAA-02", "https://x.gov.in/docs/b.pdf", human=True, found="Your team"),  # the team's: same document
        _source("AAA-03", "https://x.gov.in/other", verified=False),  # not usable
        _source("AAA-04", "https://x.gov.in/extra-page"),  # the app's, nobody cited it
    ]
    out = eval_view.citations_section(ROWS, rd_with(cits))
    h = out["headline"]
    assert h["links"] == 4  # a (once for two questions), b.pdf, lost, news/c
    assert h["counts_with_team"][eval_view.SAME] == 1 and h["counts_with_team"][eval_view.DOC] == 1
    assert h["with_team"] == 2 and h["ai_alone"] == 1  # without the team's row the document is not covered
    assert h["team_rows"] == 1
    by_link = {r["Human link"]: r for r in out["table"]}
    assert by_link["https://x.gov.in/b.pdf"]["With the team's links"] == eval_view.DOC
    assert by_link["https://x.gov.in/b.pdf"]["By the AI alone"] == eval_view.NOT_FOUND
    assert [e["Citation ID"] for e in out["extras"]] == ["AAA-04"]


def test_on_a_clean_run_the_two_headline_numbers_are_equal():
    out = eval_view.citations_section(ROWS, rd_with([_source("AAA-01", "https://x.gov.in/a")]))
    assert out["headline"]["with_team"] == out["headline"]["ai_alone"] == 1


@pytest.mark.skipif(not BASELINE.exists(), reason="the saved baseline is not on this machine")
def test_the_saved_baseline_reproduces_the_earlier_3_of_64_from_a_copy(tmp_path):
    src = BASELINE / "Parastatal" / "cities" / "Bengaluru"
    copy = tmp_path / "Parastatal" / "cities" / "Bengaluru"
    copy.mkdir(parents=True)
    for name in ("ASICS_Bengaluru_Sources.xlsx", "sources_summary.json"):
        shutil.copy(src / name, copy / name)
    settings = NS(outputs_dir=tmp_path / "nowhere", outputs_root=tmp_path / "nowhere")
    (run,) = eval_runs.list_runs(settings, "Bengaluru", baseline=tmp_path)
    rd = eval_runs.load_run(run)
    rows = eval_view.eval_rows("Bengaluru")
    assert eval_view.citations_section(rows, rd)["headline"]["links"] == 64
    (group,) = eval_view.step1_advanced(rows, rd, "Bengaluru")
    assert group["capture"] == {"links": 64, "exact": 2, "soft": 1, "not_found": 61}  # the earlier "3 of 64"


# -- section 2: answers (free, rough) -------------------------------------------------------------------------------
def test_the_rough_answer_match_compares_facts_and_says_when_it_cannot():
    assert ea.compare("", "x")[0] == ea.CANT and ea.compare("x", "")[0] == ea.CANT
    flag, _ = ea.compare(
        "BDA Act, 1976 section 12 gives the jurisdiction; area 1200 sq km.",
        "The BDA Act, 1976 (section 12) defines the area as 1,200 sq km.",
    )
    assert flag == ea.MATCH
    assert ea.compare("Budget FY 2022-23 is published.", "The budget for 2019 is published.")[0] == ea.DIFFERS
    assert ea.compare("The charter is not published.", "A citizen charter is published on the site.")[0] == ea.DIFFERS
    assert ea.compare("Reasoning only.", "Another thing entirely here.")[0] == ea.CANT
    assert ea.tally([ea.MATCH, ea.CANT, ea.DIFFERS])["comparable"] == 2  # can't compare is never a match


def test_the_answers_section_shows_the_cant_compare_count_and_skips_thin_sections():
    step2 = {("AAA", "UPD1A"): {"answer": "Act 1976 section 12, 1200 km", "score": 5}}
    humans = {("city", "aaa", "UPD1A"): {"text": "Act 1976 section 12 and 1200 km", "refs": "Provision: 12"}}
    out = eval_view.answers_section(ROWS, rd_with([], step2), humans, min_share=0.5)
    h = out["headline"]
    assert h["rough_match"] == 1 and h["cant_compare"] == 1 and h["questions"] == 2
    assert out["human_on_file"] == {"UPD": "1 of 2"} and out["no_human_answer_sections"] == []
    thin = eval_view.answers_section(ROWS, rd_with([], step2), humans, min_share=0.9)
    assert thin["no_human_answer_sections"] == ["UPD"] and thin["headline"]["cant_compare"] == 2
    assert all(r["Why"].startswith("no human answer on file") for r in thin["table"])


# -- section 3: scores -----------------------------------------------------------------------------------------------
def test_scores_show_the_difference_exact_and_within_one_band():
    step2 = {("AAA", "UPD1A"): {"score": 5.0, "confidence": "High"}, ("AAA", "UPD1B"): {"score": 5.0}}
    levels = {"UPD1B": (0.0, 2.5, 5.0)}
    out = eval_view.scores_section(ROWS, rd_with([], step2), levels)
    first, second = out["table"]
    assert first["Result"] == "Exact" and first["Difference (AI - human)"] == 0
    assert second["Result"] == "Within one band" and second["Difference (AI - human)"] == 2.5
    assert out["headline"]["exact_pct"] == "50%" and out["headline"]["within_one_pct"] == "100%"
    blank = eval_view.scores_section(ROWS, rd_with([], {}), levels)
    assert blank["headline"]["blank"] == 2 and blank["headline"]["scored"] == 0
    assert eval_view.scores_section(ROWS, rd_with([], step2), {})["table"][1]["Result"] == "Further off"


def test_two_runs_side_by_side_and_the_excel_download():
    a = [{"Agency": "A", "Question": "Q1", "Result": "Exact"}, {"Agency": "A", "Question": "Q2", "Result": "Exact"}]
    b = [{"Agency": "A", "Question": "Q1", "Result": "Exact"}, {"Agency": "A", "Question": "Q2", "Result": "Further off"}]
    both = eval_view.side_by_side(a, b, ("Agency", "Question"), ("Result",))
    assert [r["Changed"] for r in both] == ["No", "Yes"] and both[1]["Result (B)"] == "Further off"
    data = eval_view.to_xlsx({"By question": both})
    assert data[:2] == b"PK"  # an xlsx, made in memory


# -- the human answers and the Step 2 reader (small made-up workbooks) -----------------------------------------------
def test_the_human_answers_come_from_the_scorer_comment_and_step2_answers_are_read(tmp_path):
    wb = Workbook()
    wb.active.title = "Configuration"
    ws = wb.create_sheet("DPG 1a")
    ws.append(["Question Code", "DPG 1a"])
    ws.append(["City", "Parastatal Name", "Response Summary", "Score", "Provision", "Scorer Comments (Why the score was given)"])
    ws.append(["Bengaluru", "BDA", None, 5, "Section 12", "Per the Act the area is defined."])
    ws.append(["Bengaluru", "BMTC", None, 0, None, None])
    human = tmp_path / "PARASTATAL_DPG_human.xlsx"
    wb.save(human)
    got = eval_runs.human_answers([human])
    assert got[("bengaluru", "bda", "DPG1A")]["text"] == "Per the Act the area is defined."
    assert got[("bengaluru", "bda", "DPG1A")]["refs"] == "Provision: Section 12"
    assert got[("bengaluru", "bmtc", "DPG1A")]["text"] == ""

    wb2 = Workbook()
    ws2 = wb2.active
    ws2.title = "Scoring - Bengaluru"
    ws2.append(["Parastatal", "Question ID", "Answer", "Proposed Score", "Class", "Confidence"])
    ws2.append(["Bengaluru Development Authority", "DPG-1a", "The area is defined.", 5, "Full", "High"])
    book = tmp_path / "ASICS_x_Phase2.xlsx"
    wb2.save(book)
    step2 = eval_runs.read_step2(book, {"bda": "BDA", "bengaluru development authority": "BDA"})
    assert step2[("BDA", "DPG1A")]["answer"] == "The area is defined." and step2[("BDA", "DPG1A")]["score"] == 5


# -- Step 1 and the hook never see the evaluation files --------------------------------------------------------------
def test_step_1_and_the_link_hook_never_import_the_eval_modules_or_read_the_eval_yaml():
    banned = ("eval_view", "eval_runs", "eval_answers", "eval_set", "eval_expected_sites")
    src = PROJECT_ROOT / "src" / "asics_agent"
    files = [*(src / "crawl").glob("*.py"), *(src / "agents").rglob("*.py"), *(src / "links").glob("*.py")]
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        for word in banned:
            assert word not in text, f"{f.relative_to(PROJECT_ROOT)} mentions {word}"


# -- the page ---------------------------------------------------------------------------------------------------------
def eval_script():
    import streamlit as st

    import eval_page

    eval_page.render(st.session_state["settings"], None)


def _fake_sections(monkeypatch):
    rows = ROWS
    monkeypatch.setattr(eval_view, "eval_rows", lambda city=None: [r for r in rows if True])
    cits = [_source("AAA-01", "https://x.gov.in/a"), _source("AAA-02", "https://x.gov.in/b.pdf", human=True, found="Your team")]
    step2 = {("AAA", "UPD1A"): {"answer": "Act 1976 section 12", "score": 5.0, "confidence": "High"}}
    monkeypatch.setattr(eval_runs, "load_run", lambda run: rd_with(cits, step2))
    monkeypatch.setattr(eval_runs, "human_answers", lambda paths: {("city", "aaa", "UPD1A"): {"text": "Act 1976 section 12", "refs": ""}})
    monkeypatch.setattr(eval_view, "step1_advanced", lambda rows, rd, city, sites=None: [])


def test_the_page_has_a_city_and_a_run_and_computes_a_section_only_when_it_is_opened(settings, monkeypatch):
    city_dir(settings.outputs_dir, summary={"ignore_team_links": False},
             answers=[("20261125-075942-d140", None), ("20261203-140004-55bb", "draft")])  # fmt: skip
    monkeypatch.setattr(eval_runs, "BASELINE", settings.outputs_root / "no_baseline")
    calls = []
    real = eval_view.citations_section
    monkeypatch.setattr(eval_view, "citations_section", lambda *a, **k: calls.append(1) or real(*a, **k))
    _fake_sections(monkeypatch)
    at = AppTest.from_function(eval_script, default_timeout=120)
    at.session_state["settings"] = settings
    at.run()
    assert not at.exception, at.exception
    keys = {s.key for s in at.selectbox}
    assert {"eval_city", "eval_run_Bengaluru"} <= keys
    assert not {k for k in keys if "strict" in k or "draft" in k}  # the old pickers are gone
    assert not calls and not at.metric  # nothing is computed until a section is opened
    assert any("Default" in m.value for m in at.markdown)  # the run's mode shows as a small label
    at.toggle(key="eval_show_citations").set_value(True).run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Human citations covered, with the team's links"].startswith("2 of 4")
    assert metrics["Human citations covered, by the AI alone"].startswith("1 of 4")
    assert len(calls) == 1
    at.toggle(key="eval_show_answers").set_value(True).run()
    at.toggle(key="eval_show_scores").set_value(True).run()
    assert not at.exception, at.exception
    labels = {m.label for m in at.metric}
    assert {"Rough match, for the reviewer to check", "Can't compare", "Exact match", "Within one band"} <= labels
    assert len(calls) == 1  # cached per city and run
    assert any(d.proto.label == "Download as Excel" for d in at.get("download_button"))
    assert not (settings.scoring_dir / "evals").exists()  # the page never writes into scoring/


def test_compare_with_another_run_and_the_advanced_fold(settings, monkeypatch):
    city_dir(settings.outputs_dir, summary={"ignore_team_links": False},
             answers=[("20261125-075942-d140", None), ("20261203-140004-55bb", "draft")])  # fmt: skip
    monkeypatch.setattr(eval_runs, "BASELINE", settings.outputs_root / "no_baseline")
    _fake_sections(monkeypatch)
    at = AppTest.from_function(eval_script, default_timeout=120)
    at.session_state["settings"] = settings
    at.run()
    at.checkbox(key="eval_compare").check().run()
    assert not at.exception, at.exception
    assert "eval_run_b_Bengaluru" in {s.key for s in at.selectbox}
    at.toggle(key="eval_show_scores").set_value(True).run()
    assert not at.exception, at.exception
    assert any("Run A" in d.value.columns for d in at.dataframe if hasattr(d.value, "columns"))
    assert [e.label for e in at.expander] == ["Advanced"]
    text = " ".join(i.value for i in at.info)
    assert "DEV and TEST mean two things" in text
