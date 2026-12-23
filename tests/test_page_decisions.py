"""Build 5a: the decision tool for the site crawl (crawl/page_decisions.py) with a FAKE transport. No key is sent anywhere,
no Google call is made. Plugged into run_site_crawl by build 5b (tests/test_site_decisions_feed.py runs it end to end)."""

import ast
import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from asics_agent import gemini_decisions as gd
from asics_agent.config import get_settings
from asics_agent.crawl import page_decisions as pd
from asics_agent.crawl import state
from asics_agent.crawl.decide import QuestionInfo
from asics_agent.crawl.state import CrawlState, Page
from asics_agent.gemini import BudgetExceeded
from asics_agent.links.fetch_chain import norm_key

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"
QS = [
    QuestionInfo("DPG 3", "Does the parastatal maintain an active website?", "scored by x", "site", "check"),
    QuestionInfo("DPG 5a", "Annual budget", "scored by y", "budget", "check"),
    QuestionInfo("DPG 7b", "Are service channels accessible?", "scored by z", "channels", "check"),
    QuestionInfo("UPD 1a", "Is there a plan?", "", "plan", ""),
]


@pytest.fixture
def settings():
    return dataclasses.replace(get_settings(), site_decisions=True)


def text(i: int, marker: str = "") -> str:
    return " ".join(f"word{i}x{j}" for j in range(160)) + f" {marker}"


class Fake:
    """A fake Decisions API. `rules` maps a marker found in the input to {question code: p_yes}."""

    def __init__(self, rules=None, base=0.05, gate=0.97):
        self.rules, self.base, self.gate = rules or {}, base, gate
        self.requests = []
        self.mode = "ok"

    def handler(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        if self.mode == "500":
            return httpx.Response(500, text="boom")
        if self.mode == "block":
            return httpx.Response(200, json={"prompt_feedback": {"block_reason": "SAFETY"}})
        answers = {}
        for k in body["questions"]:
            code = k.replace("_", " ")
            p = self.gate if code == "DPG 3" else self.base
            for marker, hits in self.rules.items():
                if marker in body["input"] and code in hits:
                    p = hits[code]
            answers[k] = {"type": "noul", "noul": p, "confidence": max(p, 1 - p)}
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 700, "total_output_tokens": 0, "total_tokens": 700}})

    def client(self, caps=None):
        return gd.GeminiDecisions(env={"GEMINI_API_KEY": KEY}, transport=httpx.MockTransport(self.handler), budget=caps, sleep=lambda s: None)


def add_page(db, tmp_path, i, body=None, *, status=state.DONE, kind="page", depth=1, raw=0.0, title=None):
    url = f"https://agency.example/p{i}"
    f = tmp_path / f"p{i}.txt"
    f.write_text(body if body is not None else text(i), encoding="utf-8")
    db.add(Page(key=norm_key(url), url=url, host="agency.example", depth=depth, status=status, kind=kind, title=title or f"Title {i}",
                content_path=str(f), decision_raw=raw, seq=i))  # fmt: skip
    return norm_key(url)


def run(db, tmp_path, settings, fake, *, questions=QS, caps=None, run_spend=None, existing=frozenset(), cache=None, clock=None, agency="Test Water Board"):
    caps = caps or pd.Caps(settings.site_decisions_budget_agency_usd, run_spend or gd.Spend(settings.site_decisions_budget_run_usd))
    kw = {"clock": clock} if clock else {}
    return pd.run_decisions(db, agency=agency, questions=questions, client=fake.client(caps), settings=settings, caps=caps,
                            cache=cache or pd.DecisionCache(tmp_path / "cache"), existing_keys=existing, **kw)  # fmt: skip


@pytest.fixture
def db(tmp_path):
    return CrawlState(tmp_path / "crawl.db")


# -- setup check: the key ---------------------------------------------------------------------------------------
def test_with_the_tool_off_nothing_is_checked(settings):
    off = dataclasses.replace(settings, site_decisions=False)
    assert pd.preflight(off, env={}) == []
    pd.require_ready(off, env={})  # no exception: the old rules run


def test_with_the_tool_on_and_no_key_the_run_is_refused_with_a_clear_message(settings):
    problems = pd.preflight(settings, env={})
    assert len(problems) == 1 and "GEMINI_API_KEY" in problems[0] and "export GEMINI_API_KEY" in problems[0]
    assert "not started" in problems[0] and "turn the decision tool off" in problems[0]
    with pytest.raises(pd.DecisionSetupError, match="GEMINI_API_KEY"):
        pd.require_ready(settings, env={})
    with pytest.raises(pd.DecisionSetupError):
        pd.require_ready(settings, env={"GEMINI_API_KEY": "   "})  # blank is missing


def test_with_a_key_the_tool_is_ready_and_the_key_is_never_in_a_message(settings):
    assert pd.preflight(settings, env={"GEMINI_API_KEY": KEY}) == []
    bad = dataclasses.replace(settings, site_decisions_budget_run_usd=0.0)
    assert KEY not in " ".join(pd.preflight(bad, env={"GEMINI_API_KEY": KEY})) and pd.preflight(bad, env={"GEMINI_API_KEY": KEY})


def test_the_settings_defaults_are_the_agreed_ones():
    s = get_settings()
    assert s.site_decisions is False and s.site_decisions_model == "gemini-decision-2" and s.site_decisions_p_min == 0.5
    assert s.site_decisions_known_gates == ("DPG 3",) and (s.site_decisions_gate_share, s.site_decisions_gate_min_pages) == (0.30, 30)
    assert (s.site_decisions_budget_agency_usd, s.site_decisions_budget_run_usd) == (2.0, 10.0)
    assert (s.site_assess_budget_agency_usd, s.site_assess_budget_run_usd, s.site_decisions_keep_per_agency) == (3.0, 15.0, 100)
    assert (s.site_decisions_crawl_minutes, s.site_crawl_parent_pages, s.site_crawl_doc_pages) == (120.0, 800, 100)


def test_expected_cost_for_the_portal_line(settings):
    c = pd.expected_cost(settings, agencies=3)
    assert c["calls_per_agency"] == 900 and c["expected_per_agency_usd"] == 1.53 and c["expected_usd"] == 4.59
    assert (c["stop_agency_usd"], c["stop_run_usd"], c["assessor_stop_agency_usd"], c["keep_per_agency"]) == (2.0, 10.0, 3.0, 100)


# -- money ------------------------------------------------------------------------------------------------------
def test_caps_refuse_before_the_call_and_count_what_is_pending():
    run_spend = gd.Spend(10.0)
    caps = pd.Caps(1.0, run_spend)
    caps.reserve_check(0.6)
    with pytest.raises(BudgetExceeded, match="agency"):
        caps.reserve_check(0.6)  # 0.6 is reserved; a second 0.6 would pass $1
    caps.release()
    caps.reserve_check(0.6)  # the first one was given back
    caps.add(0.5)
    assert caps.spent == 0.5 and run_spend.spent == 0.5 and caps.calls == 1


def test_the_run_cap_is_shared_between_agencies():
    run_spend = gd.Spend(1.0)
    a, b = pd.Caps(5.0, run_spend), pd.Caps(5.0, run_spend)
    a.reserve_check(0.7)
    a.add(0.7)
    with pytest.raises(BudgetExceeded, match="run's"):
        b.reserve_check(0.7)


# -- a run ------------------------------------------------------------------------------------------------------
def test_pages_are_decided_gates_are_left_out_and_the_pages_that_pass_are_kept(tmp_path, settings, db):
    keys = [add_page(db, tmp_path, i, text(i, "BUDGETPAGE" if i in (1, 2) else "")) for i in range(6)]
    fake = Fake({"BUDGETPAGE": {"DPG 5a": 0.9}})
    out = run(db, tmp_path, settings, fake)
    assert out.decided == 6 and out.calls == 6 and out.gates_known == ["DPG 3"] and out.gates_dynamic == {}
    assert sorted(out.kept) == sorted([keys[1], keys[2]])  # DPG 3 passed on every page and kept none
    row = db.decision(keys[1])
    assert row["status"] == "decided" and row["kept"] == 1 and row["kept_codes"] == "DPG 5a" and row["best_code"] == "DPG 5a"
    assert row["best_p"] == 0.9 and json.loads(row["answers"])["DPG 3"] == 0.97  # the gate answer is stored, not used
    other = db.decision(keys[0])
    assert other["kept"] == 0 and other["keep_note"].startswith("below the threshold")
    assert db.get("decision_summary")["kept"] == 2


def test_the_request_holds_the_agency_name_and_title_only_when_the_header_setting_is_on(tmp_path, settings, db):
    add_page(db, tmp_path, 1, "MENU Home | About | RTI " + text(1), title="Budget 2025")
    fake = Fake()
    run(db, tmp_path, dataclasses.replace(settings, site_decisions_header=True), fake)
    body = fake.requests[0]
    assert "WEBSITE OF: Test Water Board" in body["input"] and "PAGE TITLE: Budget 2025" in body["input"]
    assert "MENU Home | About | RTI" in body["input"]  # raw: the menu is not cleaned away
    assert set(body["questions"]) == {"DPG_3", "DPG_5a", "DPG_7b", "UPD_1a"} and body["model"] == "gemini-decision-2"
    assert all("How it is scored" not in q["instructions"] for q in body["questions"].values())  # lean
    assert body["input"].endswith("\n")


def test_the_header_is_off_by_default_and_the_input_is_the_replay_variant_d_input_byte_for_byte(tmp_path, settings, db):
    from asics_agent import decision_replay as dr
    from asics_agent.config import Settings

    assert Settings.__dataclass_fields__["site_decisions_header"].default is False and settings.site_decisions_header is False
    body_text = "MENU Home | About | RTI " + text(1)
    long_text = " ".join(f"w{i}" for i in range(settings.site_decisions_max_page_tokens * 4 + 50))  # over the cap: cut to one window
    for i, body in ((1, body_text), (2, long_text)):
        add_page(db, tmp_path, i, body, title=f"Title {i}")
    fake = Fake()
    run(db, tmp_path, settings, fake)
    live = {r["input"] for r in fake.requests}
    pages = {}
    for i in (1, 2):
        raw = (tmp_path / f"p{i}.txt").read_text(encoding="utf-8", errors="replace")
        pages[i] = dr.SavedPage(i, "A1", f"https://agency.example/p{i}", "page", f"Title {i}", raw)
    plans, pays = dr.build_plan(pages, [1, 2], {"A1": list(QS)}, "D")  # the replay, variant D, no --header
    assert {pl.input for pl in plans} == live and len(live) == 2
    assert not any("WEBSITE OF" in x or "PAGE TITLE" in x for x in live)
    assert {k: v for r in fake.requests for k, v in r["questions"].items()} == pays[("A1", True)].questions  # the same lean questions


def test_the_cache_key_holds_the_header_setting_so_the_two_modes_never_share_an_answer(tmp_path, settings, db):
    add_page(db, tmp_path, 1)
    cache = pd.DecisionCache(tmp_path / "cache")
    fake = Fake()
    run(db, tmp_path, settings, fake, cache=cache)
    assert len(fake.requests) == 1
    run(db, tmp_path, settings, fake, cache=cache)  # same mode again: from the saved decision, no call
    assert len(fake.requests) == 1
    on = dataclasses.replace(settings, site_decisions_header=True)
    run(db, tmp_path, on, fake, cache=cache)  # the other mode asks again
    assert len(fake.requests) == 2 and "WEBSITE OF" in fake.requests[1]["input"]
    run(db, tmp_path, on, fake, cache=pd.DecisionCache(tmp_path / "cache2"))  # an empty cache, header on: asks again
    assert pd.cache_key("m", "q", "same input", False) != pd.cache_key("m", "q", "same input", True)
    other = CrawlState(tmp_path / "other.db")
    add_page(other, tmp_path, 1)
    n = len(fake.requests)
    run(other, tmp_path, settings, fake, cache=cache)  # a new crawl file: the header-off answer is in the cache
    run(other, tmp_path, on, fake, cache=cache)  # and so is the header-on answer
    assert len(fake.requests) == n


def test_both_the_portal_and_the_command_line_read_the_same_setting(monkeypatch):
    from asics_agent.config import get_settings

    monkeypatch.delenv("ASICS_SITE_DECISIONS_HEADER", raising=False)
    get_settings.cache_clear()
    try:
        assert get_settings().site_decisions_header is False
        monkeypatch.setenv("ASICS_SITE_DECISIONS_HEADER", "1")
        get_settings.cache_clear()
        assert get_settings().site_decisions_header is True
    finally:
        monkeypatch.delenv("ASICS_SITE_DECISIONS_HEADER", raising=False)
        get_settings.cache_clear()
    root = Path(__file__).resolve().parents[1]
    assert "site_decisions_header" not in (root / "app.py").read_text(encoding="utf-8")  # no tick, nothing shown
    assert "site_decisions_header" not in (root / "decision_panel.py").read_text(encoding="utf-8")


def test_the_pair_rule_is_p_yes_at_or_above_the_threshold(tmp_path, settings, db):
    a, b = add_page(db, tmp_path, 1, text(1, "AAA")), add_page(db, tmp_path, 2, text(2, "BBB"))
    run(db, tmp_path, settings, Fake({"AAA": {"DPG 5a": 0.5}, "BBB": {"DPG 5a": 0.4999}}))
    assert db.decision(a)["kept"] == 1 and db.decision(b)["kept"] == 0 and db.decision(b)["keep_note"].startswith("below the threshold")


def test_a_rerun_costs_nothing_and_a_new_run_reuses_the_cache(tmp_path, settings, db):
    add_page(db, tmp_path, 1, text(1, "BUDGETPAGE"))
    add_page(db, tmp_path, 2)
    fake = Fake({"BUDGETPAGE": {"DPG 5a": 0.9}})
    run(db, tmp_path, settings, fake)
    assert len(fake.requests) == 2
    out = run(db, tmp_path, settings, fake)  # the same crawl state again
    assert len(fake.requests) == 2 and out.calls == 0 and out.cache_hits == 2 and len(out.kept) == 1
    db2 = CrawlState(tmp_path / "other.db")  # a different run's state, the same cache folder and the same pages
    for i, body in ((1, text(1, "BUDGETPAGE")), (2, text(2))):
        add_page(db2, tmp_path, i, body)
    out2 = run(db2, tmp_path, settings, fake)
    assert len(fake.requests) == 2 and out2.calls == 0 and out2.cache_hits == 2 and len(out2.kept) == 1


def test_a_changed_question_set_or_page_text_asks_again(tmp_path, settings, db):
    add_page(db, tmp_path, 1)
    fake = Fake()
    run(db, tmp_path, settings, fake)
    run(db, tmp_path, settings, fake, questions=QS[:3])
    assert len(fake.requests) == 2
    (tmp_path / "p1.txt").write_text(text(1, "EDITED"), encoding="utf-8")
    run(db, tmp_path, settings, fake, questions=QS[:3])
    assert len(fake.requests) == 3


def test_errors_and_blocked_pages_are_not_cached_and_are_retried(tmp_path, settings, db):
    k = add_page(db, tmp_path, 1)
    fake = Fake()
    fake.mode = "500"
    out = run(db, tmp_path, settings, fake)
    assert db.decision(k)["status"] == pd.NOT_ERROR and out.counts == {pd.NOT_ERROR: 1}
    fake.mode = "block"
    run(db, tmp_path, settings, fake)
    assert db.decision(k)["status"] == pd.NOT_BLOCKED
    fake.mode, n = "ok", len(fake.requests)
    out = run(db, tmp_path, settings, fake)
    assert len(fake.requests) == n + 1 and db.decision(k)["status"] == "decided" and out.calls == 1


# -- gate rule ----------------------------------------------------------------------------------------------------
def many(db, tmp_path, n, passing):
    keys = [add_page(db, tmp_path, i, text(i, "HIT" if i < passing else "")) for i in range(n)]
    return keys


def test_a_question_passing_on_more_than_30_percent_of_pages_is_a_gate(tmp_path, settings, db):
    many(db, tmp_path, 40, 13)  # 32.5%
    out = run(db, tmp_path, settings, Fake({"HIT": {"DPG 7b": 0.9}}))
    assert list(out.gates_dynamic) == ["DPG 7b"] and out.gates_dynamic["DPG 7b"] == pytest.approx(0.325, abs=0.001)
    assert out.kept == [] and out.gates_known == ["DPG 3"]  # the only questions that passed were gates


def test_exactly_30_percent_is_not_a_gate(tmp_path, settings, db):
    many(db, tmp_path, 40, 12)
    out = run(db, tmp_path, settings, Fake({"HIT": {"DPG 7b": 0.9}}))
    assert out.gates_dynamic == {} and len(out.kept) == 12


def test_under_30_decided_pages_there_is_no_dynamic_gate_but_dpg_3_is_always_one(tmp_path, settings, db):
    many(db, tmp_path, 20, 15)  # 75% but only 20 pages
    out = run(db, tmp_path, settings, Fake({"HIT": {"DPG 7b": 0.9}}))
    assert out.gates_dynamic == {} and out.gates_known == ["DPG 3"] and len(out.kept) == 15


def test_the_known_gates_are_a_setting(tmp_path, settings, db):
    add_page(db, tmp_path, 1, text(1, "HIT"))
    s = dataclasses.replace(settings, site_decisions_known_gates=("dpg  3", "DPG 7b"))
    out = run(db, tmp_path, s, Fake({"HIT": {"DPG 7b": 0.9}}))
    assert out.gates_known == ["DPG 3", "DPG 7b"] and out.kept == []


# -- pages the tool cannot judge --------------------------------------------------------------------------------
def test_scans_image_only_pages_and_empty_pages_make_no_call_and_say_why(tmp_path, settings, db):
    scan = add_page(db, tmp_path, 1, "", status=state.SCAN)
    thin = add_page(db, tmp_path, 2, "Organization Structure Visitors Counter 4,228,935")
    empty = add_page(db, tmp_path, 3, "   ")
    thin_status = add_page(db, tmp_path, 4, "", status=state.THIN)
    good = add_page(db, tmp_path, 5)
    fake = Fake()
    out = run(db, tmp_path, settings, fake)
    assert len(fake.requests) == 1 and out.decided == 1
    assert db.decision(scan)["status"] == pd.NOT_SCAN and db.decision(empty)["status"] == pd.NOT_TEXT
    assert db.decision(thin)["status"] == pd.NOT_IMAGE and "A person should look" in db.decision(thin)["detail"]
    assert db.decision(thin_status)["status"] == pd.NOT_IMAGE and db.decision(good)["status"] == "decided"
    assert out.counts == {pd.NOT_SCAN: 1, pd.NOT_IMAGE: 2, pd.NOT_TEXT: 1}
    assert sorted(out.examples[pd.NOT_IMAGE]) == ["https://agency.example/p2", "https://agency.example/p4"]


def test_a_page_that_is_too_long_is_decided_on_its_first_part_and_flagged(tmp_path, settings, db):
    k = add_page(db, tmp_path, 1, "\n".join(f"line {i} of a very long page with words" for i in range(4000)))
    s = dataclasses.replace(settings, site_decisions_max_page_tokens=2000)
    fake = Fake()
    out = run(db, tmp_path, s, fake)
    row = db.decision(k)
    assert row["status"] == "decided" and row["cut"] == 1 and "too long" in row["detail"] and out.too_long == 1
    assert len(fake.requests[0]["input"]) < 2000 * 4 * 1.2


# -- budgets and time -------------------------------------------------------------------------------------------
def test_the_agency_cap_stops_calls_before_they_are_sent_and_the_likeliest_pages_go_first(tmp_path, settings, db):
    keys = [add_page(db, tmp_path, i, raw=float(i)) for i in range(8)]  # page 7 has the best link score
    one = pd.dt.estimate_tokens(pd.dt.build_input(text(0), title="Title 0", site="Test Water Board")) + pd.dt.question_payload(QS, lean=True).tokens
    cap = gd.estimate_usd("gemini-decision-2", one * pd.SAFETY) * 2.5  # room for two calls
    s = dataclasses.replace(settings, site_decisions_workers=1)
    fake = Fake()
    caps = pd.Caps(cap, gd.Spend(10.0))
    out = run(db, tmp_path, s, fake, caps=caps)
    assert len(fake.requests) == 2 and out.counts == {pd.NOT_BUDGET: 6} and out.stopped == "budget"
    decided = [k for k in keys if db.decision(k)["status"] == "decided"]
    assert decided == [keys[6], keys[7]]  # the two best scores
    assert "agency's decision cap" in db.decision(keys[0])["detail"] and caps.spent <= cap


def test_the_run_cap_is_named_when_it_is_the_one_that_stops(tmp_path, settings, db):
    k = add_page(db, tmp_path, 1)
    out = run(db, tmp_path, settings, Fake(), run_spend=gd.Spend(0.0))
    assert out.counts == {pd.NOT_BUDGET: 1} and "run's decision cap" in db.decision(k)["detail"]


def test_the_time_cap_marks_the_rest_not_decided_without_a_call(tmp_path, settings, db):
    keys = [add_page(db, tmp_path, i) for i in range(4)]
    ticks = iter(range(0, 10_000, 100))
    s = dataclasses.replace(settings, site_decisions_minutes=3.0, site_decisions_workers=1)  # 180 s; the clock moves 100 s a look
    fake = Fake()
    out = run(db, tmp_path, s, fake, clock=lambda: next(ticks))
    assert out.stopped == "time" and len(fake.requests) < 4 and out.counts.get(pd.NOT_TIME, 0) >= 1
    assert all(db.decision(k)["status"] in ("decided", pd.NOT_TIME) for k in keys)


# -- the keep rule ----------------------------------------------------------------------------------------------
def test_kept_pages_are_ranked_and_the_cap_marks_the_rest(tmp_path, settings, db):
    keys = [add_page(db, tmp_path, i, text(i, f"M{i}M")) for i in range(5)]
    rules = {f"M{i}M": {"DPG 5a": 0.60 + i * 0.05} for i in range(5)}
    rules["M4M"] = {"DPG 5a": 0.95, "UPD 1a": 0.8}
    s = dataclasses.replace(settings, site_decisions_keep_per_agency=3)
    out = run(db, tmp_path, s, Fake(rules))
    assert out.kept == [keys[4], keys[3], keys[2]] and out.kept_over_cap == [keys[1], keys[0]]
    assert db.decision(keys[4])["kept_codes"] == "DPG 5a, UPD 1a" and db.decision(keys[4])["passing"] == 2
    row = db.decision(keys[0])
    assert row["kept"] == pd.KEPT_OVER_CAP and "cap of 3" in row["keep_note"]


def test_a_page_that_is_already_a_row_is_never_kept_again(tmp_path, settings, db):
    a, b = add_page(db, tmp_path, 1, text(1, "HIT")), add_page(db, tmp_path, 2, text(2, "HIT"))
    out = run(db, tmp_path, settings, Fake({"HIT": {"DPG 5a": 0.9}}), existing={a})
    assert out.kept == [b] and db.decision(a)["kept"] == 0 and "already a Citation Sheet row" in db.decision(a)["keep_note"]


def test_the_state_file_keeps_the_decisions_between_runs(tmp_path, settings):
    path = tmp_path / "s.db"
    db = CrawlState(path)
    k = add_page(db, tmp_path, 1, text(1, "HIT"))
    run(db, tmp_path, settings, Fake({"HIT": {"DPG 5a": 0.9}}))
    db.close()
    again = CrawlState(path)
    assert again.decision(k)["kept_codes"] == "DPG 5a" and k in again.decisions() and again.get("decision_summary")["decided"] == 1
    with pytest.raises(ValueError):
        again.save_decision(k, nonsense=1)


# -- questions and isolation ------------------------------------------------------------------------------------
def test_the_questions_of_an_agency_come_from_the_bank_and_include_the_gate_question(settings):
    from asics_agent import parastatal_types as pt
    from asics_agent.models import Parastatal

    p = Parastatal(id="X", name="X", type=pt.LABEL_CODES["Water Supply entity"], revenue_raising=True, capex_mandate=True)
    qs = pd.questions_for(p, settings)
    codes = {q.code for q in qs}
    assert "DPG 3" in codes and len(qs) > 20 and all(isinstance(q, QuestionInfo) for q in qs)


def test_the_decision_step_imports_no_evaluation_code_and_the_builder_uses_it():
    src = Path(pd.__file__).read_text(encoding="utf-8")
    mods = [n.module or "" for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)]
    assert not [m for m in mods if "eval" in m or "scoring" in m or "replay" in m]
    builder = Path(__file__).resolve().parents[1] / "src" / "asics_agent" / "agents" / "links_builder.py"
    assert "page_decisions" in builder.read_text(encoding="utf-8")  # plugged in by build 5b
