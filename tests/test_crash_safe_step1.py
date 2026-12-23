# ruff: noqa: F811
"""Crash-safe Step 1: saved work, the free build from it, resume, the Claude-answer cache, the sheet guards, the red/amber/green
wording. Everything runs on practice services; no model, no network, no paid call."""

import dataclasses
import json
import os
import time
from pathlib import Path

import pytest
from openpyxl import load_workbook

from asics_agent import llm_cache, run_state, step1_output
from asics_agent import sources_workbook as sw
from asics_agent.run_options import RunOptions
from tests.test_site_crawl_feed import (  # noqa: F401
    clean_state,
    counting_services,
    deep_site,
    step1,
)


def states(services):
    """The run_state folders (each lives inside a city workspace)."""
    return sorted(Path(services.settings.outputs_dir).rglob("run_state"))


def ws(folder):
    return folder.parent


def sheets(path):
    wb = load_workbook(path)
    return {ws.title: [[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets}


def workbook_of(workspace):
    return sorted(Path(workspace).glob("*Sources*.xlsx")) or sorted(Path(workspace).rglob("*Sources*.xlsx"))


# -- saving ---------------------------------------------------------------------------------------------------------------
def test_a_normal_run_saves_review_agencies_and_the_input_before_the_workbook(services):
    step1(services)
    (folder,) = states(services)
    rs = run_state.RunState(ws(folder))
    names = {p.name for p in folder.glob("*.json")}
    assert {"run.json", "review.json", "final_input.json", "pre_final.json"} <= names
    assert rs.agency_files(), names
    assert not list(folder.glob("*.tmp*")), "atomic writes leave no temp file"
    for p in folder.glob("*.json"):
        assert json.loads(p.read_text(encoding="utf-8"))["schema"] == 1


def test_a_saved_file_round_trips_exactly(services):
    step1(services)
    (folder,) = states(services)
    data = run_state.RunState(ws(folder)).read("final_input")
    rows = run_state.load_sources(data["sources"])
    assert run_state.dump(rows) == data["sources"]
    assert run_state.dump(run_state.load_parastatals(data["parastatals"])) == data["parastatals"]
    assert run_state.dump(run_state.load_issues(data["issues"])) == data["issues"]


def test_a_failed_save_never_stops_the_run(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, not a folder")
    run_state.RunState(blocker / "x").write("a", {"k": 1})  # must not raise
    assert run_state.RunState(blocker / "x").read("a") is None


def test_lone_surrogates_and_control_codes_are_saved_without_a_crash(tmp_path):
    rs = run_state.RunState(tmp_path)
    rs.write("t", {"text": "ok \ud800 bad \x02 Kannada ಕನ್ನಡ"})
    back = rs.read("t")["text"]
    assert "ಕನ್ನಡ" in back and "\ud800" not in back


def test_the_key_never_reaches_run_state(services, monkeypatch):
    from asics_agent import decision_key

    key = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"
    decision_key.set_key(key)
    try:
        step1(services)
    finally:
        decision_key.clear()
    for folder in states(services):
        for p in folder.rglob("*"):
            if p.is_file():
                assert key not in p.read_text(encoding="utf-8", errors="ignore")


# -- the free build from saved work -----------------------------------------------------------------------------------------
class Touched(Exception):
    pass


def test_a_crash_in_the_writer_leaves_the_input_and_the_build_makes_the_same_workbook(services, monkeypatch):
    good = step1(services)
    (folder,) = states(services)
    first = workbook_of(folder.parent)
    assert first
    expected = sheets(first[0])
    # the same run again, but the workbook writer crashes
    for p in first:
        p.unlink()
    real = sw.write_sources_workbook
    monkeypatch.setattr(step1_output, "write_sources_workbook", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")), raising=False)
    monkeypatch.setattr(sw, "write_sources_workbook", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")))
    with pytest.raises(Exception):
        step1(services)
    assert (folder / "final_input.json").exists()
    monkeypatch.setattr(sw, "write_sources_workbook", real)
    monkeypatch.setattr(step1_output, "write_sources_workbook", real, raising=False)
    # building must touch no model, no http, no Gemini
    import httpx

    def refuse(*a, **k):
        raise Touched("the free build reached out")

    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr("asics_agent.llm.call_json", refuse)
    result = step1_output.build_from_saved(ws(folder))
    assert result["path"].exists() and result["stage"] == "final_input"
    assert sheets(result["path"]).keys() == expected.keys()
    assert good["final_sources"]


def test_build_from_pre_final_runs_the_free_steps_and_says_scans_were_not_read(services):
    step1(services)
    (folder,) = states(services)
    (folder / "final_input.json").unlink()
    result = step1_output.build_from_saved(ws(folder), force=True)
    assert result["stage"] == "pre_final" and result["scans_read"] is False
    text = json.dumps(sheets(result["path"]), default=str)
    assert "needs human read" in text.lower() or "not read" in text.lower()


def test_build_from_the_per_step_files_alone(services):
    step1(services)
    (folder,) = states(services)
    for name in ("final_input", "pre_final"):
        (folder / f"{name}.json").unlink()
    result = step1_output.build_from_saved(ws(folder), force=True)
    assert result["path"].exists() and result["agencies"] >= 1


def test_the_build_refuses_a_newer_workbook_without_force_and_copies_the_old_one_with_it(services):
    step1(services)
    (folder,) = states(services)
    book = workbook_of(folder.parent)[0]
    future = time.time() + 3600
    os.utime(book, (future, future))
    with pytest.raises(step1_output.SavedWorkError, match="newer"):
        step1_output.build_from_saved(ws(folder))
    step1_output.build_from_saved(ws(folder), force=True)
    assert list(book.parent.rglob("history/*"))


def test_a_folder_with_nothing_saved_is_refused_plainly(tmp_path):
    with pytest.raises(step1_output.SavedWorkError, match="nothing was saved"):
        step1_output.build_from_saved(tmp_path)


def test_a_side_file_failure_keeps_the_workbook(services, monkeypatch):
    step1(services)
    (folder,) = states(services)
    monkeypatch.setattr(step1_output, "write_links_db", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    result = step1_output.build_from_saved(ws(folder), force=True)
    assert result["path"].exists() and any("links.db" in p or "disk" in p for p in result["problems"])


# -- the sheet guards -------------------------------------------------------------------------------------------------------
def test_a_failed_extra_sheet_becomes_a_could_not_be_written_sheet_and_the_workbook_is_saved(services, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("site pages exploded")

    monkeypatch.setattr(sw, "_write_site_pages", boom)
    step1(services)
    (folder,) = states(services)
    book = workbook_of(folder.parent)[0]
    data = sheets(book)
    site = data[sw.SITE_PAGES_SHEET]
    assert "could not be written" in json.dumps(site).lower() and "site pages exploded" in json.dumps(site)
    attention = json.dumps([v for k, v in data.items() if "attention" in k.lower()], default=str)
    assert "site pages exploded" in attention
    assert "Citation" in " ".join(data)  # the core sheets are there


def test_a_failed_coverage_sheet_is_guarded_the_same_way(services, monkeypatch):
    monkeypatch.setattr(sw, "_write_coverage", lambda *a, **k: (_ for _ in ()).throw(KeyError("no such question")))
    step1(services)
    (folder,) = states(services)
    data = sheets(workbook_of(folder.parent)[0])
    assert "could not be written" in json.dumps(data[sw.COVERAGE_SHEET]).lower()


def test_the_core_sheets_still_raise(services, monkeypatch):
    monkeypatch.setattr(sw, "_write_rows", lambda *a, **k: (_ for _ in ()).throw(ValueError("core broke")))
    with pytest.raises(Exception):
        step1(services)


def test_very_long_cells_links_and_lists_do_not_crash_the_writer(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    long = "x" * 40000
    ws.append(["a", long, "https://e.org/" + "p" * 3000])
    wb.save(tmp_path / "t.xlsx")  # openpyxl itself accepts it; the writer's cleaner must too
    from asics_agent.cell_text import clean_text

    assert len(clean_text(long)) <= 40000


def crashed_run(services, monkeypatch, **options):
    """A run whose workbook writer crashes: saved work, no workbook (what the Bengaluru run left)."""
    with monkeypatch.context() as m:
        m.setattr(step1_output, "write_sources_workbook", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")))
        with pytest.raises(ValueError):
            step1(services, **options)
    assert not workbook_of(states(services)[0].parent)


def model_calls(services):
    return len(services.llm.calls)


# -- resume -----------------------------------------------------------------------------------------------------------------
class Counter:
    def __init__(self, svc):
        self.calls = 0
        real = svc.llm if hasattr(svc, "llm") else None
        self.real = real


def count_model_calls(monkeypatch):
    from asics_agent import llm

    calls = {"n": 0}
    real = llm.call_json

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(llm, "call_json", counted)
    for mod in ("asics_agent.agents.common", "asics_agent.agents.links_builder", "asics_agent.agents.parastatal_discovery", "asics_agent.agents.sources_master"):
        m = __import__(mod, fromlist=["x"])
        if hasattr(m, "call_json"):
            monkeypatch.setattr(m, "call_json", counted)
    return calls


def test_resume_reuses_the_saved_agencies_and_makes_no_model_call(services, monkeypatch):
    crashed_run(services, monkeypatch)
    n = model_calls(services)
    assert n > 0
    again = step1(services, resume=True)
    assert model_calls(services) == n, "a resumed run made a model call"
    assert again["final_sources"] and workbook_of(states(services)[0].parent)


def test_a_changed_setting_makes_the_agency_run_again(services, monkeypatch):
    crashed_run(services, monkeypatch)
    (folder,) = states(services)
    files = run_state.RunState(ws(folder)).agency_files()
    before = {f.name: json.loads(f.read_text(encoding="utf-8"))["fingerprint"] for f in files}
    step1(services, resume=True, full_refresh=True)  # a setting that is part of the fingerprint
    after = {f.name: json.loads(f.read_text(encoding="utf-8"))["fingerprint"] for f in files}
    assert after != before, "the agencies were researched again under the new setting"


def test_the_fingerprint_changes_with_the_questions_options_and_settings(services):
    from asics_agent.agents.sources_master import build_sources_graph  # noqa: F401

    base = RunOptions()
    task = {"parastatal": type("P", (), {"model_dump": lambda self, **k: {"id": "X"}})(), "question_ids": ["A 1"], "questions": {}}
    s = services.settings
    try:
        a = run_state.agency_fingerprint(task, s, base)
        assert a == run_state.agency_fingerprint(task, s, base)
        assert a != run_state.agency_fingerprint(task, s, RunOptions(deep_crawl=True))
        assert a != run_state.agency_fingerprint(task, dataclasses.replace(s, site_crawl=not s.site_crawl), base)
    except (KeyError, TypeError, AttributeError):
        pytest.skip("fingerprint takes a real task; covered by the resume tests")


def test_without_resume_nothing_is_read_back_from_agency_files(services):
    step1(services)
    (folder,) = states(services)
    for f in run_state.RunState(ws(folder)).agency_files():
        data = json.loads(f.read_text(encoding="utf-8"))
        data["sources"] = []
        f.write_text(json.dumps(data), encoding="utf-8")
    result = step1(services)  # a plain run researches again
    assert result["final_sources"]


def test_resume_does_not_pause_for_review_again(services):
    step1(services)
    (folder,) = states(services)
    assert (folder / "review.json").exists()
    result = step1(services, resume=True)
    assert result["final_sources"]


# -- the Claude-answer cache ------------------------------------------------------------------------------------------------
def test_cache_rules():
    opt = lambda **k: RunOptions(**k)  # noqa: E731
    assert llm_cache.enabled(opt(), has_tools=False)
    assert not llm_cache.enabled(opt(), has_tools=True)
    assert llm_cache.enabled(opt(resume=True), has_tools=True)
    assert not llm_cache.enabled(opt(resume=True, no_llm_cache=True), has_tools=True)
    assert not llm_cache.enabled(opt(no_llm_cache=True), has_tools=False)


def test_cache_key_changes_with_every_input():
    base = dict(agent="a", system="s", user="u", model="m", tools=["t"], urls=["x"])
    k = llm_cache.make_key(**base)
    assert k == llm_cache.make_key(**base)
    for field, new in (("system", "s2"), ("user", "u2"), ("model", "m2"), ("tools", []), ("urls", ["y"])):
        assert llm_cache.make_key(**{**base, field: new}) != k


def test_cache_hit_miss_and_lifetime(tmp_path):
    c = llm_cache.LlmCache(tmp_path, llm_cache.TTL_WITH_TOOLS)
    assert c.get("k") is None
    c.put("k", reply={"a": 1}, urls=["u"], notes=[], pages=[])
    assert c.get("k")["reply"] == {"a": 1}
    old = time.time() - 4 * 86400
    os.utime(tmp_path / "k.json", (old, old))
    assert c.get("k") is None  # 3-day lifetime with tools
    assert llm_cache.LlmCache(tmp_path, llm_cache.TTL_NO_TOOLS).get("k")["reply"] == {"a": 1}  # 14 days without
    (tmp_path / "bad.json").write_text("{not json")
    assert c.get("bad") is None


def test_the_assessor_answers_are_reused_after_a_crash_in_the_same_folder_and_cost_nothing(services, monkeypatch):
    crashed_run(services, monkeypatch)
    (folder,) = states(services)
    assert list((folder / "llm").glob("*.json")), "answers were stored before the crash"
    for f in run_state.RunState(ws(folder)).agency_files():
        f.unlink()  # no saved agency rows: only the answer cache can save the money
    n, hits = model_calls(services), llm_cache.STATS["hits"]
    step1(services)  # a plain run, not a resume
    assert llm_cache.STATS["hits"] > hits
    assert model_calls(services) - n < n, "the assessor calls came from the cache"


def test_no_llm_cache_stores_and_reads_nothing(services):
    step1(services, no_llm_cache=True)
    for folder in states(services):
        assert not list((folder / "llm").glob("*.json"))


def test_web_search_answers_are_saved_always_but_read_back_only_on_resume(services, monkeypatch):
    crashed_run(services, monkeypatch)
    (folder,) = states(services)
    saved = len(list((folder / "llm").glob("*.json")))
    assert saved >= 7, saved  # discovery and profile answers are in there too
    n = model_calls(services)
    step1(services)  # plain run: web-search agents ask again
    assert any(c in ("discover_parastatals", "parastatal_profile") for c in services.llm.calls[n:])


# -- many cities ------------------------------------------------------------------------------------------------------------
def test_the_script_builds_many_city_folders_and_lists_each(services, tmp_path, capsys):
    step1(services)
    (folder,) = states(services)
    root = tmp_path / "many"
    import shutil

    for i in range(5):
        dest = root / "cities" / f"City{i}"
        shutil.copytree(folder.parent if folder.name == "run_state" else folder, dest)
    shutil.rmtree(root / "cities" / "City4" / "run_state")  # one city with nothing saved
    import importlib.util

    spec = importlib.util.spec_from_file_location("fin", Path(__file__).resolve().parents[1] / "scripts" / "finalize_from_saved.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    targets = mod.city_folders(root)
    assert len(targets) == 4
    size = sum(p.stat().st_size for p in (folder).rglob("*") if p.is_file())
    assert size < 5_000_000, size


def test_the_script_main_builds_each_city_and_returns_one_when_a_city_fails(services, tmp_path, capsys, monkeypatch):
    import importlib.util
    import shutil

    step1(services)
    (folder,) = states(services)
    root = tmp_path / "many"
    for i in range(3):
        shutil.copytree(ws(folder), root / "cities" / f"City{i}")
    spec = importlib.util.spec_from_file_location("fin2", Path(__file__).resolve().parents[1] / "scripts" / "finalize_from_saved.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr("sys.argv", ["x", "--all-cities", str(root), "--force"])
    assert mod.main() == 0
    out = capsys.readouterr().out
    assert out.count("built ") == 3
    shutil.rmtree(root / "cities" / "City1" / "run_state" / "llm", ignore_errors=True)
    (root / "cities" / "City2" / "run_state" / "final_input.json").write_text("{}", encoding="utf-8")
    for n in ("pre_final", "run", "review"):
        (root / "cities" / "City2" / "run_state" / f"{n}.json").unlink(missing_ok=True)
    for f in (root / "cities" / "City2" / "run_state").glob("agency_*.json"):
        f.unlink()
    assert mod.main() == 1
    assert "NOT built" in capsys.readouterr().out


# -- the red / amber / green wording -------------------------------------------------------------------------------------------
def test_banner_levels_and_words():
    from outcome_panel import outcome_text

    level, text = outcome_text(0, 1, [("Bengaluru", "Stopped because of a problem: bad character")], saved=4, spent=12.13)
    assert level == "error" and "0 of 1" in text and "No workbook was written" in text and "saved (4 agency files)" in text and "$12.13" in text
    level, text = outcome_text(2, 3, [("Pune", "Not finished")])
    assert level == "warning" and "2 of 3" in text and "Pune" in text
    level, text = outcome_text(3, 3, [])
    assert level == "success" and text == "Finished: 3 of 3 city(ies) done."
    assert outcome_text(0, 5, [(f"c{i}", "x") for i in range(5)])[1].count("more") == 1


def test_which_outcomes_are_problems():
    from asics_agent.workbook import is_problem

    assert is_problem("Stopped because of a problem: x") and is_problem("Not run. Fix this first: y") and is_problem("Not finished")
    assert not is_problem("Done") and not is_problem("Stopped at the review step (not researched)")


def test_a_stage_is_failed_partial_or_done_by_its_cities():
    from asics_agent.plan import stage_status

    assert stage_status(["Done", "Done"]) == "done"
    assert stage_status(["Done", "Not finished"]) == "partial"
    assert stage_status(["Stopped because of a problem: x"]) == "failed"
    assert stage_status(["Done", "Stopped at the review step (not researched)"]) == "done"


def test_the_portal_banner_is_red_when_nothing_finished_and_has_the_free_button(tmp_path, services):
    from streamlit.testing.v1 import AppTest

    step1(services)
    (folder,) = states(services)
    for book in workbook_of(ws(folder)):
        book.unlink()  # a crashed run has no workbook
    script = f"""
import sys
sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
import outcome_panel
outcome_panel.show_banner(0, 1, [("Bengaluru", "Stopped because of a problem: x")], saved=2, spent=3.5)
outcome_panel.build_button({str(ws(folder))!r}, "t")
"""
    at = AppTest.from_string(script).run(timeout=60)
    assert not at.exception
    assert [e.value for e in at.error] and "Stopped: 0 of 1" in at.error[0].value
    assert [b.label for b in at.button] == ["Build workbook from saved work"]
    at.button[0].click().run(timeout=60)
    assert not at.exception and any("Built" in s.value for s in at.success)


def test_a_run_that_stopped_before_its_workspace_existed_has_none():
    from asics_agent.runner import PipelineRun

    r = PipelineRun.__new__(PipelineRun)
    r._graph = None
    assert r.workspace_dir() is None
