# ruff: noqa: F811
"""Build 5b: the decision tool inside Step 1 (run_site_crawl), end to end with practice services and a FAKE Decisions API.
No Google call, no key is sent anywhere."""

import dataclasses
import json
import os
import re
import sqlite3
from pathlib import Path

import httpx
import pytest

from asics_agent import decision_key
from asics_agent import gemini_decisions as gd
from asics_agent.crawl import page_decisions as pd
from asics_agent.run_options import RunOptions
from tests.test_site_crawl_feed import (  # noqa: F401  (fixtures and helpers of the existing harness)
    clean_state,
    counting_services,
    crawl_dbs,
    deep_site,
    step1,
)

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"


@pytest.fixture(autouse=True)
def no_key_between_tests(monkeypatch):
    decision_key.clear()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    pd._RUN_SPEND.clear()
    yield
    decision_key.clear()


class FakeApi:
    """Every page that mentions 'Annual' passes the budget question; DPG 3 passes everywhere (the gate)."""

    def __init__(self, marker="Annual"):
        self.marker, self.requests = marker, []

    def handler(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        out = {}
        for k in body["questions"]:
            code = k.replace("_", " ")
            p = 0.97 if code == "DPG 3" else (0.9 if self.marker in body["input"] and code.startswith("DPG 5") else 0.04)
            out[k] = {"type": "noul", "noul": p, "confidence": max(p, 1 - p)}
        return httpx.Response(200, json={"answers": out, "usage": {"total_input_tokens": 500, "total_output_tokens": 0, "total_tokens": 500}})

    def factory(self, caps):
        return gd.GeminiDecisions(env={"GEMINI_API_KEY": KEY}, transport=httpx.MockTransport(self.handler), budget=caps, sleep=lambda s: None)


def with_tool(svc, api=None, **settings):
    s = dataclasses.replace(svc.settings, site_decisions=False, **settings)
    return dataclasses.replace(svc, settings=s, decision_client_factory=(api or FakeApi()).factory)


def test_with_the_tick_on_and_no_key_the_run_does_not_start_and_nothing_is_fetched(services, deep_site, tmp_path):
    svc, counts = counting_services(with_tool(services), tmp_path)
    with pytest.raises(pd.DecisionSetupError, match="GEMINI_API_KEY"):
        step1(svc, deep_crawl=True, site_decisions=True)
    # (the runner refuses before anything starts, see the next test; this is the guard inside the crawl itself)
    assert not crawl_dbs(services) and not any('annual-report' in u for u in counts)  # the deep crawl never began


def test_the_runner_refuses_before_any_thread_starts(services):
    from asics_agent.runner import refuse_if_decision_tool_not_ready

    with pytest.raises(pd.DecisionSetupError):
        refuse_if_decision_tool_not_ready(services.settings, RunOptions(deep_crawl=True, site_decisions=True), "sources")
    refuse_if_decision_tool_not_ready(services.settings, RunOptions(deep_crawl=True), "sources")  # off: fine
    refuse_if_decision_tool_not_ready(services.settings, RunOptions(site_decisions=True), "answers")  # Step 2: not its business


def test_a_decision_run_keeps_the_pages_that_pass_and_labels_them_for_the_origin_regex(services, deep_site, tmp_path):
    decision_key.set_key(KEY)
    api = FakeApi()
    svc, counts = counting_services(with_tool(services, api), tmp_path)
    result = step1(svc, deep_crawl=True, site_decisions=True)
    rows = {s.url: s for s in result["final_sources"] if s.parastatal_id == "SWB"}
    kept = rows[f"{deep_site}budget/annual-report"]
    assert re.search(r"crawl: site, depth \d+, rank \d+, target decision\.", kept.notes)
    assert "Decision tool (" in kept.notes and "best question DPG" in kept.notes
    assert kept.question_ids and all(not q.startswith("DPG 3") for q in kept.question_ids)  # the gate is not an id
    assert f"{deep_site}rti/pio" not in rows  # nothing passed on it
    assert set(counts.values()) == {1}
    assert api.requests and all(KEY not in json.dumps(r) for r in api.requests)
    issues = [i.message for i in result.get("issues", []) if "Decision tool" in i.message] if isinstance(result, dict) else []
    assert issues, "the Needs Attention block must have the decision lines"


def test_existing_rows_are_never_changed_and_get_no_question_ids(services, deep_site, tmp_path):
    decision_key.set_key(KEY)
    plain = step1(services, deep_crawl=False)
    svc, _ = counting_services(with_tool(services), tmp_path)
    deep = step1(svc, deep_crawl=True, site_decisions=True)
    old = {s.url: s for s in plain["final_sources"] if s.parastatal_id == "SWB"}
    new = {s.url: s for s in deep["final_sources"] if s.parastatal_id == "SWB"}
    for url, row in old.items():
        assert url in new
        assert new[url].question_ids == row.question_ids and "Decision tool" not in (new[url].notes or "")


def test_the_old_rules_run_when_the_tool_is_off_even_with_a_key(services, deep_site, tmp_path):
    decision_key.set_key(KEY)
    api = FakeApi()
    svc, _ = counting_services(with_tool(services, api), tmp_path)
    result = step1(svc, deep_crawl=True)
    assert not api.requests
    child = next(s for s in result["final_sources"] if s.url.endswith("budget/annual-report"))
    assert re.search(r"target (?!decision)\w+", child.notes)


def test_the_assessor_cap_stops_assessing_and_says_which_pages_were_left(services, deep_site, tmp_path):
    decision_key.set_key(KEY)
    svc, _ = counting_services(with_tool(services, FakeApi(marker="Annual"), site_assess_budget_agency_usd=0.0001), tmp_path)
    # the preflight refuses a cap of 0; a tiny cap above 0 lets the first group fail its check instead
    result = step1(svc, deep_crawl=True, site_decisions=True)
    msgs = [i.message for i in result["issues"]] if "issues" in result else []
    assert any("assessor's money cap" in m for m in msgs)


def test_an_assessor_cap_of_zero_refuses_the_run(services, deep_site, tmp_path):
    decision_key.set_key(KEY)
    svc, counts = counting_services(with_tool(services, site_assess_budget_run_usd=0.0), tmp_path)
    with pytest.raises(pd.DecisionSetupError, match="assessor"):
        step1(svc, deep_crawl=True, site_decisions=True)
    assert not crawl_dbs(services) and not any('annual-report' in u for u in counts)


# -- the key never reaches a file or a log ----------------------------------------------------------------------------
def test_the_key_is_never_in_any_file_log_message_or_repr(services, deep_site, tmp_path, caplog):
    caplog.set_level("DEBUG")
    decision_key.set_key(KEY)
    svc, _ = counting_services(with_tool(services), tmp_path)
    result = step1(svc, deep_crawl=True, site_decisions=True)
    assert KEY not in os.environ.values()  # never put in the environment
    for text in (repr(decision_key._held), str(decision_key._held), repr(decision_key.status_text()), caplog.text):
        assert KEY not in text
    assert KEY not in json.dumps(result.get("issues", []), default=str) if isinstance(result, dict) else True
    seen = 0
    for root in {Path(services.settings.outputs_dir), tmp_path}:
        for f in root.rglob("*"):
            if f.is_file():
                seen += 1
                assert KEY.encode() not in f.read_bytes(), f
    assert seen > 5
    # the crawl state file, read as bytes and as rows
    for db in crawl_dbs(services):
        assert KEY.encode() not in db.read_bytes()
        con = sqlite3.connect(db)
        assert KEY not in json.dumps([list(r) for r in con.execute("SELECT * FROM decisions")], default=str)


def test_errors_and_refusals_never_contain_the_key(services):
    decision_key.set_key(KEY)
    bad = dataclasses.replace(services.settings, site_decisions=True, site_decisions_budget_run_usd=0.0)
    with pytest.raises(pd.DecisionSetupError) as e:
        pd.require_ready(bad)
    assert KEY not in str(e.value)
    with pytest.raises(gd.DecisionError) as e2:
        gd.GeminiDecisions(env={"GEMINI_API_KEY": KEY}, transport=httpx.MockTransport(lambda r: httpx.Response(401, text=f"bad key {r.headers.get('x-goog-api-key')}")), sleep=lambda s: None).decide("x", {"q": {"type": "noul", "instructions": "i"}}, est_input_tokens=10)
    assert KEY not in str(e2.value) and KEY not in repr(e2.value)


def test_the_key_box_status_never_shows_the_key(monkeypatch):
    assert decision_key.status() == "none" and "no" in decision_key.status_text()
    decision_key.set_key(f"  {KEY}  ")
    assert decision_key.get() == KEY and decision_key.status() == "box"
    assert KEY not in decision_key.status_text()
    decision_key.clear()
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    assert decision_key.status() == "terminal" and KEY not in decision_key.status_text()
    decision_key.set_key("x")
    assert decision_key.status() == "box"  # the box wins over the variable
    assert "GEMINI_API_KEY" not in os.environ or os.environ["GEMINI_API_KEY"] == KEY  # nothing was written to the environment


# -- 5c: what the person sees ------------------------------------------------------------------------------------------
def test_site_pages_gets_three_columns_only_when_the_tool_ran(services, deep_site, tmp_path):
    from asics_agent.crawl import run as crawl_run
    from asics_agent.crawl.state import CrawlState

    decision_key.set_key(KEY)
    svc, _ = counting_services(with_tool(services), tmp_path)
    step1(svc, deep_crawl=True, site_decisions=True)
    db = CrawlState(crawl_dbs(services)[0])
    rows = crawl_run.site_page_rows(db)
    assert all(len(r) == len(crawl_run.SITE_PAGES_COLUMNS) + 3 for r in rows)
    by_url = {r[0]: r for r in rows}
    status, best, kept = by_url[f"{deep_site}budget/annual-report"][-3:]
    assert status == "decided, kept" and best.startswith("DPG 5") and kept
    assert by_url[f"{deep_site}rti/pio"][-3] == "decided, not kept"
    old = crawl_run.site_page_rows(db, with_decisions=False)
    assert all(len(r) == len(crawl_run.SITE_PAGES_COLUMNS) for r in old)


def test_a_run_without_the_tool_has_the_old_site_pages_columns(services, deep_site):
    from asics_agent.crawl import run as crawl_run
    from asics_agent.crawl.state import CrawlState

    step1(services, deep_crawl=True)
    db = CrawlState(crawl_dbs(services)[0])
    assert all(len(r) == len(crawl_run.SITE_PAGES_COLUMNS) for r in crawl_run.site_page_rows(db))


def test_the_pre_run_cost_lines_show_both_costs_and_the_hard_stops(services):
    from asics_agent import costs

    s = dataclasses.replace(services.settings, site_decisions=False)
    off = costs.estimate(s, 1, 2, True)
    on = costs.estimate(s, 1, 2, True, True)
    text = " ".join(on.extra_lines)
    assert "Decision tool (Gemini" in text and "Source assessor on the kept pages" in text
    assert "Hard stops: $2.00 per agency, $10.00 per run" in text and "$3.00 per agency, $15.00 per run" in text
    assert "Decision tool" not in " ".join(off.extra_lines)
    assert costs.estimate(s, 1, 2, None, True).extra_lines == []  # no deep crawl: the tick has no effect
    assert on.usd == off.usd  # neither is in the headline total


def test_the_portal_tick_is_off_by_default_and_the_key_box_is_hidden(services):
    from streamlit.testing.v1 import AppTest

    script = """
import dataclasses
import decision_panel
from asics_agent.config import get_settings
s = decision_panel.render(get_settings(), deep_on=True, agencies=2, prefix="t")
import streamlit as st
st.session_state["result"] = s
"""
    at = AppTest.from_string(script, default_timeout=30).run()
    assert not at.exception
    tick = at.checkbox[0]
    assert tick.label == "Use the decision tool (needs the Gemini key)" and tick.value is False
    assert at.session_state["result"] == (None, [])
    assert not at.text_input  # no key box until the tick is on
    tick.check().run()
    assert at.text_input[0].proto.type == 1  # PASSWORD: the box hides what is typed
    assert any("Gemini key set: no" in c.value for c in at.caption)
    assert at.session_state["result"][0] is True and at.error  # the refusal is shown on the screen
    box = at.text_input[0]
    box.input(KEY).run()
    at.button(key="t_keep_key").click().run()
    assert decision_key.status() == "box"
    shown = " ".join([*(c.value for c in at.caption), *(e.value for e in at.error), *(m.value for m in at.markdown)])
    assert KEY not in shown and any("Gemini key set: yes" in c.value for c in at.caption)
    assert at.text_input[0].value == "" and KEY not in repr(at.session_state)
    assert not at.error and at.session_state["result"] == (True, [])


def test_the_tick_cannot_be_used_without_the_deep_crawl():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(
        "import decision_panel\nfrom asics_agent.config import get_settings\ndecision_panel.render(get_settings(), deep_on=False, agencies=1, prefix='u')",
        default_timeout=30,
    ).run()
    assert at.checkbox[0].disabled and not at.text_input
