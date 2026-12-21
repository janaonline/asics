"""The "Check these websites" part of the confirm_scope screen, run with Streamlit's headless AppTest.

The real `website_choices` function is taken out of app.py (importing app.py would start the whole portal) and
run on fake agencies: one confirmed, one proposed, one with no website. Nothing here uses a model or the network.
"""

import ast
import textwrap
from pathlib import Path

from streamlit.testing.v1 import AppTest

from asics_agent import review_websites

APP = Path(__file__).resolve().parents[1] / "app.py"


def _function_source(name: str) -> str:
    text = APP.read_text()
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(text, node)
    raise AssertionError(f"{name} not found in app.py")


AGENCIES = [
    {"id": "BWSSB", "name": "Water Board", "official_website": "https://bwssb.example.gov.in/",
     "website_status": "confirmed"},
    {"id": "CRUT", "name": "Transport Trust", "official_website": "https://crut.example.org/",
     "website_status": "proposed",
     "website_check": {"url": "https://crut.example.org/", "score": 40, "band": "Not confirmed",
                       "status_reason": "no government page names the agency next to the link"}},
    {"id": "BMTC", "name": "Bus Corporation", "official_website": "", "website_status": ""},
]


def screen(include_city: bool = True, agencies=None, opens=None) -> AppTest:
    """`opens` maps an address to the fake home page check's answer (default "yes"): no network here."""
    script = (
        "import streamlit as st\n"
        "from asics_agent import review_websites\n\n"
        + _function_source("website_choices")
        + "\n\n"
        f"AGENCIES = {agencies if agencies is not None else AGENCIES!r}\n"
        f"OPENS = {opens or {}!r}\n"
        "CALLS = st.session_state.setdefault('calls', [])\n"
        "def probe(url):\n"
        "    CALLS.append(url)\n"
        "    return OPENS.get(url, 'yes')\n"
        f"st.session_state['result'] = website_choices('x', AGENCIES, {include_city}, probe)\n"
    )
    return AppTest.from_string(script, default_timeout=30).run()


def test_the_group_renders_without_error_and_shows_the_reason():
    at = screen()
    assert not at.exception
    assert any("Check these websites" in m.value for m in at.markdown)
    assert any("no government page names" in m.value.lower() for m in at.markdown)
    assert any(review_websites.NO_SITE in m.value for m in at.markdown)


def test_every_agency_has_a_box_and_only_the_confirmed_one_starts_ticked():
    at = screen()
    keys = ["site-url-x-BMTC", "site-url-x-BWSSB", "site-url-x-CRUT"]
    assert sorted(t.key for t in at.text_input) == keys
    assert [c.value for c in at.checkbox if c.key != "site-ok-x-BWSSB"] == [False, False]
    assert at.text_input(key="site-url-x-CRUT").value == "https://crut.example.org/"


def test_a_confirmed_agency_keeps_its_line_and_has_an_editable_box_already_ticked():
    at = screen(agencies=[AGENCIES[0]])
    assert not at.exception
    box = at.text_input(key="site-url-x-BWSSB")
    assert box.value == "https://bwssb.example.gov.in/" and not box.disabled
    tick = at.checkbox(key="site-ok-x-BWSSB")
    assert tick.value is True and not tick.disabled
    assert at.session_state["result"] == {}  # untouched: nothing to save
    assert "Home page opens: yes" in [c.value for c in at.caption]
    text = " ".join(m.value for m in at.markdown)
    assert "Water Board" in text and "Confirmed automatically, proof from page" in text


def test_every_agency_is_listed_and_each_address_gets_one_home_page_check():
    at = screen(opens={"https://crut.example.org/": "needs browser"})
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert all(name in text for name in ("Water Board", "Transport Trust", "Bus Corporation"))
    captions = [c.value for c in at.caption]
    assert "Home page opens: yes" in captions
    assert "Home page opens: needs browser" in captions
    assert at.session_state["calls"] == [
        "https://bwssb.example.gov.in/",
        "https://crut.example.org/",
    ]  # no address, no request; one request per address
    at.checkbox(key="site-ok-x-CRUT").check().run()  # a rerun does not ask the website again
    assert at.session_state["calls"].count("https://crut.example.org/") == 1


def test_a_warning_shows_when_the_crawl_could_not_start():
    at = screen(opens={"https://bwssb.example.gov.in/": "no"})
    warnings = [w.value for w in at.warning]
    assert any("may not start" in w for w in warnings)  # the confirmed one that does not open
    assert any("until this website is confirmed" in w for w in warnings)  # the proposed one
    assert any("no website address" in w for w in warnings)  # the one with no address
    at.checkbox(key="site-ok-x-CRUT").check().run()
    assert not any(
        "until this website is confirmed" in w.value for w in at.warning
    )  # ticking confirms it, so the crawl can start


def test_editing_a_confirmed_address_is_a_persons_confirmation_of_a_new_address():
    at = screen(agencies=[AGENCIES[0]], opens={"https://bwssb.new.gov.in": "needs browser"})
    at.text_input(key="site-url-x-BWSSB").set_value("https://bwssb.new.gov.in").run()
    assert not at.exception
    assert at.session_state["result"] == {
        "BWSSB": {"website": "https://bwssb.new.gov.in", "confirmed": True}
    }
    assert "https://bwssb.new.gov.in" in at.session_state["calls"]  # home page check again
    assert "Home page opens: needs browser" in [c.value for c in at.caption]


def test_nothing_changed_gives_no_choice():
    assert screen().session_state["result"] == {}


def test_ticking_with_no_address_change_gives_confirmed():
    at = screen()
    at.checkbox(key="site-ok-x-CRUT").check().run()
    assert not at.exception
    assert at.session_state["result"] == {"CRUT": {"website": "https://crut.example.org/", "confirmed": True}}


def test_a_missing_website_cannot_be_ticked_until_an_address_is_typed():
    at = screen()
    assert at.checkbox(key="site-ok-x-BMTC").disabled
    at.text_input(key="site-url-x-BMTC").set_value("https://bmtc.example.in").run()
    assert not at.checkbox(key="site-ok-x-BMTC").disabled
    assert at.session_state["result"] == {"BMTC": {"website": "https://bmtc.example.in", "confirmed": False}}


def test_the_boxes_are_locked_when_the_city_is_left_out():
    at = screen(include_city=False)
    assert all(t.disabled for t in at.text_input) and all(c.disabled for c in at.checkbox)


def test_a_wrong_address_goes_through_the_screen_and_is_rejected_with_a_message(monkeypatch):
    from tests.test_website_discovery import agency, fake_world

    from asics_agent.agents import website_review
    from asics_agent.models import WebsiteCheck

    at = screen()
    at.text_input(key="site-url-x-CRUT").set_value("not an address").run()
    choices = at.session_state["result"]
    assert choices == {"CRUT": {"website": "not an address", "confirmed": False}}
    services, run = fake_world(monkeypatch, {})
    p = agency("CRUT", official_website="https://crut.example.org/", website_status="proposed",
               website_check=WebsiteCheck(url="https://crut.example.org/", score=40))
    out, issues = website_review.apply_website_choices(services, run, [p], choices)
    assert out[0].official_website == "https://crut.example.org/" and out[0].website_status == "proposed"
    assert any("not a web address" in i.message for i in issues)


def test_an_older_resume_value_without_a_website_key_changes_nothing(services):
    """The real confirm_scope stop: resume with the old shape ({"action": "edit", "parastatals": [...]})."""
    from langgraph.types import Command

    from asics_agent.agents.sources_master import build_sources_graph
    from asics_agent.runner import new_checkpointer

    graph = build_sources_graph(services, checkpointer=new_checkpointer())
    config = {"configurable": {"thread_id": "old-resume"}}
    inputs = {"city": "sample_city_a", "only_questions": ["UPD 1"]}  # no auto_approve: it stops for review
    graph.invoke(inputs, config)
    paused = graph.get_state(config)
    assert paused.next == ("confirm_scope",)
    before = {p.id: (p.official_website, p.website_status) for p in paused.values["parastatals"]}
    ids = list(before)
    for decision in (
        {"action": "edit", "parastatals": ids},  # older screen: no "websites" key
        {"action": "edit", "parastatals": ids, "websites": None},
    ):
        graph = build_sources_graph(services, checkpointer=new_checkpointer())
        graph.invoke(inputs, config := {"configurable": {"thread_id": f"r-{id(decision)}"}})
        result = graph.invoke(Command(resume=decision), config)
        after = {p.id: (p.official_website, p.website_status) for p in result["parastatals"]}
        assert after == before
        assert not any("website confirmed by a person" in i.message for i in result["issues"])
