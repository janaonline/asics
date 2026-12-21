"""The crawl opens the confirmed home page itself, a home page our own chain opened is Verified, the two
"not from a search" warnings are gone for a confirmed site, and the review screen lists every agency with a
free home page check. Practice mode, fake pages, temp files: no model call, no network."""

import httpx
import pytest

from asics_agent import review_websites
from asics_agent.agents import common, links_builder
from asics_agent.agents.final_qa import qa_sources
from asics_agent.models import AccessCheck, Source

INPUTS = {"city": "sample_city_a", "only_questions": ["UPD 1"], "auto_approve": True}


def _words(n=200):
    return " ".join(f"word{i}" for i in range(n))


@pytest.fixture
def menu_site(monkeypatch):
    """The practice agency's home page with a four-link menu; the website profiler leaves NO home page row
    (like BWSSB: its own fetch was refused), so only the crawl itself can open the home page."""
    from asics_agent import practice

    monkeypatch.setattr(
        "asics_agent.agents.parastatal_discovery.website_status",
        lambda best, checks: ("confirmed", ""),
    )
    monkeypatch.setattr(
        "asics_agent.agents.parastatal_discovery.vet_source", lambda *a, **k: (None, [])
    )
    base = practice.SITE
    menu = "".join(
        f"<li><a href='/{n}'>{n.title()}</a></li>" for n in ("about", "budget", "rti", "gallery")
    )
    pages = dict(practice.PAGES)
    pages[base] = (
        f"<html><body><nav class='menu'><ul>{menu}</ul></nav><p>{practice.SITE_TEXT}</p>"
        f"<p>{_words()}</p></body></html>"
    )
    for n in ("about", "budget", "rti", "gallery"):
        pages[f"{base}{n}"] = f"<html><body><p>{n} page. {_words()}</p></body></html>"
    monkeypatch.setattr(practice, "PAGES", pages)
    return base


def _swb_home(result):
    return next(
        s
        for s in result["final_sources"]
        if s.parastatal_id == "SWB" and s.source_type.lower() == "official website"
    )


def _messages(result):
    return [i.message for i in result["final_issues"]]


def test_a_confirmed_site_with_no_home_row_starts_the_crawl_before_the_finder(
    services, menu_site, monkeypatch
):
    from asics_agent.agents.sources_master import build_sources_graph

    labels = []
    real = links_builder.vet_many

    def spy(*args, **kwargs):
        labels.append(kwargs.get("label", "Checking links"))
        return real(*args, **kwargs)

    monkeypatch.setattr(links_builder, "vet_many", spy)
    result = build_sources_graph(services).invoke(INPUTS)
    assert "Opening the home page" in labels
    first_finder = labels.index("Checking links") if "Checking links" in labels else len(labels)
    assert labels.index("Opening the home page") < first_finder
    assert labels.index("Opening the site's menu links") < first_finder
    home = _swb_home(result)
    assert home.verification_status == "Verified" and "SITE-CRAWL: complete, 4 of 4" in home.notes
    urls = {s.url for s in result["final_sources"] if s.parastatal_id == "SWB"}
    assert {f"{menu_site}{n}" for n in ("about", "budget", "rti", "gallery")} <= urls


def test_a_browser_rendered_home_page_is_accepted(services, menu_site, monkeypatch):
    from asics_agent.agents.sources_master import build_sources_graph
    from asics_agent.links import marks

    real = common.check_url_staged

    def browser(url, *args, **kwargs):
        check = real(url, *args, **kwargs)
        if url == menu_site and check.verification_status == "Verified":
            check.copy_type = marks.BROWSER
        return check

    monkeypatch.setattr(common, "check_url_staged", browser)
    result = build_sources_graph(services).invoke(INPUTS)
    assert "SITE-CRAWL: complete" in _swb_home(result).notes
    assert _swb_home(result).copy_type == marks.BROWSER


def test_a_failing_home_page_gives_the_exact_reason(services, menu_site, monkeypatch):
    from asics_agent.agents.sources_master import build_sources_graph

    real = common.check_url_staged

    def refused(url, *args, **kwargs):
        if url == menu_site:
            return AccessCheck(
                url=url,
                checked_at="2026-12-21T08:00:00+00:00",
                verification_status="Human Verification Required",
                failure="network",
                reasons=[
                    "Could not be opened: ConnectTimeout: timed out.",
                    "Tried: plain HTTP (no answer from the website); browser render (Chromium): "
                    "TimeoutError: Page.goto: Timeout 40000ms exceeded.; Wayback: no archived copy.",
                ],
            )
        return real(url, *args, **kwargs)

    monkeypatch.setattr(common, "check_url_staged", refused)
    result = build_sources_graph(services).invoke(INPUTS)
    mine = [m for m in _messages(result) if m.startswith("Site crawl: the home page")]
    assert mine, _messages(result)
    text = mine[0]
    assert menu_site in text and "Human Verification Required" in text
    assert "ConnectTimeout" in text and "Tried: plain HTTP" in text and "browser render" in text
    assert "did not open (an archived" not in text
    assert f"{menu_site}budget" not in {s.url for s in result["final_sources"]}


def test_a_home_page_the_assessor_doubts_stays_verified_and_the_crawl_runs(
    services, menu_site, monkeypatch
):
    from asics_agent.agents.sources_master import build_sources_graph
    from asics_agent.models import Parastatal  # noqa: F401

    real = common.assess_source

    def doubtful(svc, run, parastatal, candidate, source):
        reply = real(svc, run, parastatal, candidate, source)
        if candidate.home_page:
            reply = reply.model_copy(update={"useful": False})
        return reply

    monkeypatch.setattr(common, "assess_source", doubtful)
    result = build_sources_graph(services).invoke(INPUTS)
    home = _swb_home(result)
    assert home.verification_status == "Verified" and home.provenance == "website_check"
    assert "SITE-CRAWL: complete" in home.notes
    assert not [m for m in _messages(result) if "could not be opened, but it still has" in m]


def _row(provenance, url="https://w.example.gov.in/en"):
    return Source(
        parastatal_id="W",
        citation_id="W-01",
        title="Home",
        url=url,
        provenance=provenance,
        verification_status="Verified",
        accessibility="Public",
        checked_at="2026-12-21T08:00:00+00:00",
    )


def test_the_two_false_warnings_are_gone_for_a_confirmed_site_only():
    homes = {"W": "https://w.example.gov.in/en/"}
    for provenance, phrase in (
        ("website_check", "came from the register or our own check"),
        ("web_search", "may be made up"),
    ):
        assert any(phrase in i.message for i in qa_sources([_row(provenance)], set()))
        assert not any(phrase in i.message for i in qa_sources([_row(provenance)], set(), homes))
    # a different page of the site, or another agency, is still checked
    other = _row("web_search", "https://w.example.gov.in/en/budget")
    assert any("may be made up" in i.message for i in qa_sources([other], set(), homes))


# -- the review screen ------------------------------------------------------------------------------
def test_home_opens_is_one_plain_request_and_names_the_three_answers():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        path = request.url.path
        if path == "/ok":
            return httpx.Response(200, html=f"<html><body><p>{_words(80)}</p></body></html>")
        if path == "/shell":
            return httpx.Response(200, html="<html><body><div id='app'></div></body></html>")
        if path == "/blocked":
            return httpx.Response(403)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = {
        p: review_websites.home_opens(f"https://s.example{p}", client=client)
        for p in ("/ok", "/shell", "/blocked", "/gone")
    }
    assert got == {"/ok": "yes", "/shell": "needs browser", "/blocked": "needs browser", "/gone": "no"}
    assert len(calls) == 4  # one request each: no retry, no robots file, no second stage

    def boom(request):
        raise httpx.ConnectTimeout("timed out")

    dead = httpx.Client(transport=httpx.MockTransport(boom))
    assert review_websites.home_opens("https://s.example/", client=dead) == "no"
    assert review_websites.home_opens("", client=dead) == "no"


def test_the_crawl_warning_says_when_the_crawl_cannot_start():
    confirmed = {"official_website": "https://a.gov.in/", "website_status": "confirmed"}
    assert review_websites.crawl_warning(confirmed, "yes") == ""
    assert review_websites.crawl_warning(confirmed, "needs browser") == ""
    assert "may not start" in review_websites.crawl_warning(confirmed, "no")
    assert "until this website is confirmed" in review_websites.crawl_warning(
        {**confirmed, "website_status": "proposed"}, "yes"
    )
    assert "no website address" in review_websites.crawl_warning({}, None)


def test_the_confirmed_line_names_the_proof_page():
    p = {"website_check": {"name_proof_page": "https://a.gov.in/en"}}
    assert review_websites.confirmed_line(p) == (
        "Confirmed automatically, proof from page https://a.gov.in/en."
    )
    person = {"website_check": {"reasons": ["Confirmed by a person on the review screen"]}}
    assert review_websites.confirmed_line(person) == "Confirmed by a person."


def test_a_crawl_row_is_not_flagged_as_made_up_but_a_finder_row_is():
    url = "https://w.example.gov.in/en/budget"
    for label in ("crawl: menu, rank 3, target finance.", "crawl: site, depth 2, rank 5, target rti."):
        row = _row("web_search", url).model_copy(update={"notes": f"Budget page. {label}"})
        assert not any("may be made up" in i.message for i in qa_sources([row], set()))
    finder = _row("web_search", url).model_copy(update={"notes": "Budget page."})
    assert any("may be made up" in i.message for i in qa_sources([finder], set()))
    # a crawl row still gets every other check
    unopened = _row("web_search", url).model_copy(
        update={"notes": "crawl: menu, rank 1, target rti.", "checked_at": ""}
    )
    assert any("never opened" in i.message for i in qa_sources([unopened], set()))
