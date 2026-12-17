"""The portal's clean test run: its folder, eval_run.json, the Eval page's names, and that nothing real is read or
rewritten. Free: temp folders and made-up runs only; no model, no network, no Step is run."""

import dataclasses
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

from asics_agent import clean_run, costs, eval_runs
from asics_agent.categories import category_settings
from asics_agent.cities import load_register
from asics_agent.config import PROJECT_ROOT, get_settings
from asics_agent.outputs_index import refresh_index
from asics_agent.run_options import RunOptions
from asics_agent.sources_workbook import sources_path, workspace_for

NOW = datetime(2026, 12, 17, 14, 5, 9)


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(
        category_settings(get_settings(), "parastatal"),
        outputs_dir=tmp_path / "outputs" / "Parastatal",
        outputs_root=tmp_path / "outputs",
        scoring_dir=tmp_path / "scoring",
    )


def test_folder_name_and_settings_point_inside_the_clean_folder(settings):
    folder, cs = clean_run.prepare(settings, "Bengaluru", RunOptions(ignore_team_links=True), NOW, "me")
    assert folder == settings.outputs_root / "_eval_runs" / "bengaluru_20261217-140509"
    assert cs.outputs_root == folder and cs.outputs_dir == folder / "Parastatal"
    assert workspace_for(cs.outputs_dir, "Bengaluru") == folder / "Parastatal" / "cities" / "Bengaluru"
    from asics_agent.links.fetch_chain import _cache_root  # its own _cache

    assert _cache_root(cs) == folder / "_cache"
    from asics_agent.outputs_index import app_dir

    assert app_dir(cs).parent == folder  # cost records and logs too
    assert not (settings.outputs_root / "_app").exists()  # nothing made in the real tree


def test_eval_run_json_is_written_at_the_start(settings):
    for deep, expected in ((True, True), (None, False)):
        folder, _ = clean_run.prepare(
            settings, "Bengaluru", RunOptions(ignore_team_links=True, deep_crawl=deep, full_refresh=True),
            datetime(2026, 12, 17, 14, 5, 9 + (deep is None)), "sudha",
        )
        data = json.loads((folder / "eval_run.json").read_text())
        assert data["city"] == "Bengaluru" and data["started_at"] == folder_time(folder)
        assert data["ignore_team_links"] is True and data["deep_crawl"] is expected
        assert data["answer_mode"] in ("draft", "strict") and data["requested_by"] == "sudha"
        assert data["full_refresh"] is True
        assert "@" not in json.dumps(data)


def folder_time(folder: Path) -> str:
    stamp = folder.name.split("_")[1]
    return datetime.strptime(stamp, "%Y%m%d-%H%M%S").isoformat()


def test_eval_page_names_a_finished_and_a_stopped_clean_run(settings):
    # a run that stopped half way: only eval_run.json, no city folder yet
    stopped, _ = clean_run.prepare(settings, "Bengaluru", RunOptions(deep_crawl=True), NOW, "x")
    # a finished one with its summary
    done, cs = clean_run.prepare(settings, "Bengaluru", RunOptions(), datetime(2026, 12, 16, 9, 30, 0), "x")
    city = done / "Parastatal" / "cities" / "Bengaluru"
    city.mkdir(parents=True)
    (city / "ASICS_Bengaluru_Sources.xlsx").write_bytes(b"x")
    (city / "sources_summary.json").write_text(
        json.dumps({"ignore_team_links": True, "deep_crawl": False, "answer_mode": "draft"})
    )
    runs = eval_runs.list_runs(settings, "Bengaluru", baseline=None)
    labels = {r.label: r for r in runs}
    assert "17 Dec 2026 14:05 · " in next(iter(labels))  # newest first
    stopped_run = next(r for r in runs if r.incomplete)
    assert stopped_run.label.endswith("clean test run · deep crawl yes · Step 1 only · incomplete")
    assert stopped_run.clean and stopped_run.deep_crawl is True
    finished = next(r for r in runs if not r.incomplete)
    assert finished.label == "16 Dec 2026 09:30 · Default · clean test run · deep crawl no · Step 1 only"


def test_real_runs_keep_their_old_names(settings):
    city = settings.outputs_dir / "cities" / "Bengaluru"
    city.mkdir(parents=True)
    (city / "ASICS_Bengaluru_Sources.xlsx").write_bytes(b"x")
    (city / "sources_summary.json").write_text(json.dumps({"ignore_team_links": False, "deep_crawl": True}))
    (run,) = eval_runs.list_runs(settings, "Bengaluru", baseline=None)
    assert "deep crawl" not in run.label and not run.incomplete


def _fake_clean_run_with_workbooks(settings):
    folder, cs = clean_run.prepare(settings, "Bengaluru", RunOptions(), NOW, "x")
    city = workspace_for(cs.outputs_dir, "Bengaluru")
    (city / "answers" / "20261217-140600-abcd").mkdir(parents=True)
    sources_path(city, "Bengaluru").write_bytes(b"x")
    (city / "answers" / "20261217-140600-abcd" / "ASICS_Bengaluru_Answers.xlsx").write_bytes(b"x")
    (city / "ASICS_Bengaluru_Sources re-checked.xlsx").write_bytes(b"x")
    return folder


def test_normal_pages_and_step_2_planning_ignore_the_clean_folder(settings):
    _fake_clean_run_with_workbooks(settings)
    root = settings.outputs_root
    assert clean_run.find_workbooks(root, ("ASICS_*_Answers.xlsx",)) == []
    assert clean_run.find_rechecked(root) == []
    # a real workbook next to it is still found
    real = workspace_for(settings.outputs_dir, "Bengaluru")
    real.mkdir(parents=True)
    sources_path(real, "Bengaluru").write_bytes(b"x")
    assert clean_run.find_workbooks(root, ()) == [sources_path(real, "Bengaluru")]
    # Step 2 planning looks for the real workspace only: with no real workbook it finds nothing
    sources_path(real, "Bengaluru").unlink()
    assert not sources_path(workspace_for(settings.outputs_dir, "Bengaluru"), "Bengaluru").exists()
    configs, _ = load_register(settings.city_register)
    city = configs["bengaluru"] if "bengaluru" in configs else next(iter(configs.values()))
    units = costs.city_units(settings, city)  # does not count the clean run's workbook
    assert all(u is None or u.id in {p.id for p in city.parastatals} for u in units)


def test_app_uses_the_guarded_searches_and_disables_the_upload():
    source = (PROJECT_ROOT / "app.py").read_text()
    assert 'root.glob("**/cities' not in source and "outputs_dir.glob(\"**/*re-checked" not in source
    assert "clean_run.find_workbooks(" in source and "clean_run.find_rechecked(" in source
    assert "disabled=ignore_team" in source
    assert "saved separately in outputs/_eval_runs; your real workbooks are not touched." in source


def test_cache_prune_skips_the_clean_folder(settings, monkeypatch):
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    import cache_prune

    seen = []
    monkeypatch.setattr(
        "asics_agent.sources_workbook.read_sources_workbook",
        lambda book, ev: seen.append(book) or ([], [], []),
    )
    _fake_clean_run_with_workbooks(settings)
    real = workspace_for(settings.outputs_dir, "Bengaluru")
    real.mkdir(parents=True)
    sources_path(real, "Bengaluru").write_bytes(b"x")
    cache_prune.cited_keys(settings.outputs_root)
    assert seen == [sources_path(real, "Bengaluru")]


def test_the_real_start_here_is_not_rewritten(settings):
    settings.outputs_root.mkdir(parents=True)
    real_index = settings.outputs_root / "START_HERE.xlsx"
    real_index.write_bytes(b"real index")
    before = (real_index.read_bytes(), real_index.stat().st_mtime_ns)
    folder, cs = clean_run.prepare(settings, "Bengaluru", RunOptions(), NOW, "x")
    refresh_index(cs)  # what the run does when it finishes
    assert (real_index.read_bytes(), real_index.stat().st_mtime_ns) == before
    assert (folder / "START_HERE.xlsx").exists()


def test_the_estimate_counts_a_new_city_and_shows_the_deep_crawl_ceiling(settings):
    configs, _ = load_register(settings.city_register)
    city = next(iter(configs.values()))
    real = workspace_for(settings.outputs_dir, city.name)
    real.mkdir(parents=True)
    # a real workbook would change the count; the clean estimate must not read it
    sources_path(real, city.name).write_bytes(b"not a workbook")
    units = len(costs.city_units(clean_run.estimate_settings(settings), city))
    est = costs.estimate(settings, 1, units, True)
    text = " ".join(est.extra_lines)
    assert f"up to 40 deep pages per agency × $0.027" in text
    assert f"${units * 40 * 0.027:,.2f}" in text
    assert "deep pages" not in " ".join(costs.estimate(settings, 1, units, None).extra_lines)


def test_combination_text_says_what_each_option_does():
    both = clean_run.combination_text(RunOptions(ignore_team_links=True, deep_crawl=True, full_refresh=True))
    assert "deep site crawl" in both and "changes nothing here" in both and "switched off" in both
    plain = clean_run.combination_text(RunOptions(ignore_team_links=True))
    assert "deep crawl no" in plain and "always searches everything" in plain


# -- a clean run keeps to the register's agencies ---------------------------------------------------------------
def _extras():
    from tests.test_discovery_status import item

    return [
        item("STC", "Sample Transport", "transport_corporation"),
        item("SDA", "Sample Development Authority", "development_authority"),
    ]


def test_clean_run_keeps_only_the_register_agencies_even_if_discovery_returns_extras(services):
    from tests.test_discovery_status import discovering, run_step1, team_messages

    configs, _ = load_register(services.settings.city_register)
    register_ids = [p.id for p in configs["sample_city_a"].parastatals if p.include]
    assert register_ids  # the made-up city has register agencies (SWB)
    discovering(services, _extras())
    result = run_step1(services, only_parastatals=register_ids)
    ids = {p.id for p in result["parastatals"]}
    assert ids == set(register_ids)
    assert not ids & {"STC", "SDA"}
    assert any("not added" in m and "Sample Transport" in m for m in team_messages(result))


def test_a_normal_run_still_adds_what_discovery_finds(services):
    from tests.test_discovery_status import discovering, run_step1

    discovering(services, _extras())
    ids = {p.id for p in run_step1(services)["parastatals"]}
    assert {"STC", "SDA"} <= ids


def test_start_passes_the_register_ids_only_for_a_clean_run():
    source = (PROJECT_ROOT / "app.py").read_text()
    assert "[p.id for p in configs[c].parastatals if p.include] or None for c in runnable" in source
    assert "if ignore_team\n            else None" in source  # a normal Step 1 passes nothing


# -- the Eval page's cost and time line ---------------------------------------------------------------------------
def _clean_run_object(settings, **kw):
    folder, _ = clean_run.prepare(settings, "Bengaluru", RunOptions(), NOW, "x")
    city = folder / "Parastatal" / "cities" / "Bengaluru"
    city.mkdir(parents=True)
    (city / "ASICS_Bengaluru_Sources.xlsx").write_bytes(b"x")
    (city / "sources_summary.json").write_text(json.dumps({"ignore_team_links": True}))
    (run,) = eval_runs.list_runs(settings, "Bengaluru", baseline=None)
    return folder, run


def test_cost_and_time_come_from_the_clean_folders_own_records(settings):
    folder, run = _clean_run_object(settings)
    assert eval_runs.cost_and_time(run) == "Cost and time of this run: not available"
    assert not (folder / "_app" / "usage").exists()  # reading made nothing
    usage = folder / "_app" / "usage"
    usage.mkdir(parents=True)
    (usage / "a.json").write_text(
        json.dumps({"total_usd": 5.5, "started": "2026-12-17T14:00:00", "finished": "2026-12-17T14:18:00"})
    )
    (usage / "b.json").write_text("not json")
    assert eval_runs.cost_and_time(run) == "Cost and time of this run: US$5.50, 18 min"
    # a real run's own records are never mixed in
    real = settings.outputs_root / "_app" / "usage"
    real.mkdir(parents=True)
    (real / "c.json").write_text(json.dumps({"total_usd": 99}))
    assert eval_runs.cost_and_time(run) == "Cost and time of this run: US$5.50, 18 min"


def test_the_eval_page_shows_the_line_only_for_a_clean_run():
    source = (PROJECT_ROOT / "eval_page.py").read_text()
    assert "if run.kind == eval_runs.CLEAN" in source and "eval_runs.cost_and_time(run)" in source
