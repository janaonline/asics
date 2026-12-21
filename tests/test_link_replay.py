"""The offline replay of model-led link choosing: the model side never sees the team's links, picks are checked
against the map, the budget stops the work, and the scorer agrees with the Eval page. A FAKE model only: no Gemini
call, no key, no network."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from asics_agent import eval_link_replay as ev
from asics_agent import eval_view
from asics_agent import gemini as gm
from asics_agent import link_replay as lr
from asics_agent.crawl import decide
from asics_agent.crawl.state import CrawlState, Page

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "outputs" / "_eval_runs" / "bengaluru_20261221-144402"
Q = decide.QuestionInfo("DPG 9z", "Is the annual budget published?", "Score 5 if the budget is on the website.", "Budget", "WEB")


def rows(*specs):
    return [lr.LinkRow(i, u, a, d, "", m, lr.language_of(a) if d else "", False, status) for i, (u, a, d, m, status) in enumerate(specs)]


SPECS = [
    ("https://x.gov.in/", "home", 0, False, ""),
    ("https://x.gov.in/budget", "Budget", 1, True, "queued"),
    ("https://x.gov.in/kn/a", "ಬಜೆಟ್", 1, True, "queued"),
    ("https://x.gov.in/rti", "RTI", 1, False, "done"),
]


class Fake:
    """A model that answers from rules and keeps every prompt it was given."""

    def __init__(self, picks=(1, 2), budget=None, invalid_first=False):
        self.prompts, self.picks, self.budget, self.bad = [], list(picks), budget, invalid_first

    def generate(self, prompt, system="", **kw):
        if self.budget is not None:
            self.budget.check()
        self.prompts.append(prompt)
        if self.bad:
            self.bad = False
            return gm.Reply("not json", 0.0)
        if "Group ALL the links" in prompt:
            ids = [int(line.split("|")[0]) for line in prompt.split("LINKS:\n")[1].splitlines()]
            body = {"groups": [{"name": "All", "about": "everything", "ids": ids}], "glosses": {"2": "Budget", "99": "x"}}
        else:
            body = {"picks": [{"id": i, "why": "w"} for i in [*self.picks, 77, 1]]}  # 77 is not in the map; 1 is repeated
        if self.budget is not None:
            self.budget.add(0.3)
        return gm.Reply(json.dumps(body), 0.3)


def site():
    return lr.SiteLinks("TST", "crawl db", rows(*SPECS))


# -- the model side never sees the team's links -----------------------------------------------------------------
def test_the_model_side_imports_no_evaluation_code():
    for name in ("link_replay.py", "gemini.py"):
        src = (ROOT / "src" / "asics_agent" / name).read_text(encoding="utf-8")
        imported = {n.module or "" for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
        imported |= {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names}
        assert not [m for m in imported if "eval" in m], name
        for word in ("eval_set", "human_sources", "eval_view", "team_links", "eval_rows"):
            assert word not in src, (name, word)


def test_the_replay_functions_take_no_evaluation_argument():
    import inspect

    for fn in (lr.run_agency, lr.decode_prompt, lr.pick_prompt, lr.load_links):
        assert not [p for p in inspect.signature(fn).parameters if "golden" in p or "team" in p or "human" in p]


def test_a_canary_link_held_only_by_the_scorer_never_reaches_a_prompt():
    canary = "https://x.gov.in/canary-only-the-team-cited"
    golden = [ev.Golden("TST", canary, "x.gov.in/canary-only-the-team-cited", ["DPG 9z"])]  # not in the links used
    fake = Fake()
    model = lr.GuardedModel(fake, [lr.guard_token(g.url) for g in golden if g.link_id is None])
    got = lr.run_agency(model, site(), [Q], progress=lambda m: None)
    assert fake.prompts and not any("canary" in p for p in fake.prompts)
    assert got.picks["DPG 9z"] and ev.score_agency(site(), golden, got).golden[0].url == canary  # the scorer has it


def test_the_guard_refuses_a_prompt_that_holds_a_forbidden_address_and_sends_nothing():
    fake = Fake()
    model = lr.GuardedModel(fake, ["|/secret-link|"])
    with pytest.raises(lr.LeakError):
        model.generate("a line 7|d1|M|/secret-link|text")
    assert fake.prompts == []


def test_a_prompt_holds_no_crawl_status_and_no_host():
    fake = Fake()
    lr.run_agency(fake, site(), [Q], progress=lambda m: None)
    text = "\n".join(fake.prompts)
    assert "queued" not in text and "x.gov.in" not in text and "|/budget|Budget" in text
    assert "Score 5 if the budget" in text and "DPG 9z" in text  # the question and its methodology are there


# -- what the replay does -----------------------------------------------------------------------------------------
def test_picks_are_kept_in_order_and_ids_that_are_not_in_the_map_are_dropped():
    got = lr.run_agency(Fake(), site(), [Q], progress=lambda m: None)
    assert [p["id"] for p in got.picks["DPG 9z"]] == [1, 2] and got.dropped_ids == 2  # 77 is not in the map; the repeat of 1 is not a new pick
    assert got.picks["DPG 9z"][0]["url"].endswith("/budget") and got.groups == 1


def test_a_gloss_reaches_the_question_prompt_and_a_bad_answer_is_asked_again():
    fake = Fake(invalid_first=True)
    lr.run_agency(fake, site(), [Q], progress=lambda m: None)
    assert any("ಬಜೆಟ್ (Budget)" in p for p in fake.prompts)
    assert sum("Group ALL" in p for p in fake.prompts) == 2  # the first answer was not JSON: asked once more


def test_the_budget_stops_the_questions_and_says_which_were_not_asked():
    b = gm.Budget(0.5)
    questions = [decide.QuestionInfo(f"Q{i}", "t", "m") for i in range(6)]
    got = lr.run_agency(Fake(budget=b), site(), questions, workers=1, progress=lambda m: None)
    assert got.skipped_for_budget and len(got.picks) + len(got.skipped_for_budget) == 6
    assert lr.HARD_STOP_USD == 2.0


def test_the_full_map_is_used_when_it_exists_and_the_saved_database_otherwise(tmp_path):
    crawl = tmp_path / "Parastatal" / "cities" / "Testville" / "crawl"
    crawl.mkdir(parents=True)
    db = CrawlState(crawl / "TST.db")
    db.add(Page(key="a", url="https://x.gov.in/", depth=0, anchor="home"))
    db.add(Page(key="b", url="https://x.gov.in/b", depth=1, anchor="B", status="queued"))
    db.close()
    first = lr.load_links(tmp_path, "TST")
    assert first.source == "crawl db" and len(first.links) == 2 and first.links[1].status == "queued"
    doc = {"stop_reason": "queue exhausted", "complete": True, "links": [{"url": f"https://x.gov.in/{c}", "anchor": c, "depth": 1, "in_menu": True, "language": "english"} for c in "abc"]}
    (crawl / "TST.map.json").write_text(json.dumps(doc), encoding="utf-8")
    assert lr.load_links(tmp_path, "TST").source == "map" and len(lr.load_links(tmp_path, "TST").links) == 3
    assert lr.load_links(tmp_path, "TST", source="db").source == "crawl db"
    with pytest.raises(FileNotFoundError):
        lr.load_links(tmp_path, "NONE")


# -- the scorer -----------------------------------------------------------------------------------------------------
def test_the_scorer_counts_links_pairs_and_non_english_separately():
    s = site()
    golden = [
        ev.Golden("TST", "https://x.gov.in/budget", "x.gov.in/budget", ["DPG 9z", "DPG 1a"], ev.QUEUED, 1),
        ev.Golden("TST", "https://x.gov.in/kn/a", "x.gov.in/kn/a", ["DPG 9z"], ev.QUEUED, 2, True),
        ev.Golden("TST", "https://x.gov.in/gone", "x.gov.in/gone", ["DPG 9z"], ev.NOT_SEEN),
    ]
    got = lr.run_agency(Fake(picks=(1,)), s, [Q], progress=lambda m: None)
    sc = ev.score_agency(s, golden, got)
    assert sc.model_picked == {1} and (sc.model_pairs, sc.pairs) == (1, 2)  # DPG 1a was not asked: not counted
    table = ev.result_table([sc], {"TST": got})[0]
    assert table["Team links in the links used"] == 2 and table["Model: team links picked"] == 1
    assert table["Model: picked of 'stayed queued'"] == 1 and table["Model: non-English team links picked"] == 0
    assert table["Non-English team links in the links used"] == 1
    cov = ev.coverage_table([sc])
    assert cov[0]["Seen, stayed queued"] == 2 and cov[-1]["Agency"] == "All" and cov[-1]["Team links"] == 3


def test_team_links_are_the_eval_pages_distinct_links_64_for_bengaluru():
    rows_ = eval_view.eval_rows("Bengaluru")
    tl = eval_view.team_links(rows_)
    assert len(tl) == 64
    cc = eval_view.citation_coverage(rows_, {"cities": {"Bengaluru": {"citations": []}}})
    assert cc["links"] == len(tl)  # the same count the headline makes


@pytest.mark.skipif(not RUN.is_dir(), reason="the saved run is not here")
def test_the_saved_run_gives_64_team_links_14_found_and_12_queued():
    sites = {i: lr.load_links(RUN, i, source="db") for i in ("BWSSB", "BMTC", "BDA")}
    g = ev.golden_links(RUN, "Bengaluru", sites)
    flat = [x for v in g.values() for x in v]
    assert len(flat) == 64 and {a: len(v) for a, v in g.items()} == {"BWSSB": 23, "BMTC": 29, "BDA": 12}
    assert sum(x.state == ev.FOUND for x in flat) == 14 and sum(x.state == ev.QUEUED for x in flat) == 12


@pytest.mark.skipif(not RUN.is_dir(), reason="the saved run is not here")
def test_the_coverage_only_command_is_free_and_needs_no_key(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
    r = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts" / "model_link_replay.py"), "--coverage-only", "--out", str(tmp_path)],
        capture_output=True, text=True, env=env, timeout=120,
    )  # fmt: skip
    assert r.returncode == 0 and "| All | 64 | 14 | 12 |" in r.stdout and (tmp_path / "report.md").exists()
