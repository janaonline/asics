"""Website discovery in Step 1: the agency's home page is found and checked in the discovery step, a site that
is only "proposed" is never used for answers, and a person confirms or corrects it at the review screen.

Offline: saved home pages (tests/fixtures/websites/), a fake HTTP check, no model, no network, no real workbook.
"""

from pathlib import Path
from types import SimpleNamespace

from asics_agent import review_websites
from asics_agent.agents import parastatal_discovery as pd
from asics_agent.agents import website_review, website_rule
from asics_agent.agents.links_builder import finder_domains
from asics_agent.links.trust import rate_website
from asics_agent.models import AccessCheck, Parastatal, Source, WebsiteCheck

FIXTURES = Path(__file__).parent / "fixtures" / "websites"
BWSSB_URL = "https://bwssb.karnataka.gov.in/en"
BMTC_HOST = "mybmtc.karnataka.gov.in"
NAMES = {
    "BWSSB": "Bangalore Water Supply and Sewerage Board",
    "BMTC": "Bangalore Metropolitan Transport Corporation",
    "CRUT": "Comprehensive Region Urban Transport (formerly Capital Region Urban Transport)",
}


def saved(folder: str, url: str) -> AccessCheck:
    return AccessCheck(
        url=url,
        verification_status="Verified",
        snapshot_path=str(FIXTURES / folder / "home.html"),
        content_path=str(FIXTURES / folder / "home.txt"),
    )


def unopened(url: str) -> AccessCheck:
    return AccessCheck(url=url, verification_status="Not verified", reasons=["HTTP 500."])


def fake_world(monkeypatch, pages: dict[str, str]):
    """Our own HTTP check opens only the hosts in `pages` ({host: fixture folder}); the rest do not open."""

    def staged(url, http, cache_dir, user_agent, **kw):
        host = pd.host_of(url)
        return saved(pages[host], url) if host in pages else unopened(url)

    monkeypatch.setattr(pd, "check_url_staged", staged)
    monkeypatch.setattr(website_review, "check_url_staged", staged)
    services = SimpleNamespace(http=None, settings=SimpleNamespace(user_agent="test"))
    run = SimpleNamespace(cache_dir=".", city_name="Bengaluru")
    return services, run


def agency(pid="BWSSB", **kw):
    return Parastatal(id=pid, name=NAMES.get(pid, pid), type="other", **kw)


# ---- the home page, not a deep link --------------------------------------------------------------------


def test_a_file_or_deep_link_is_cut_back_to_the_home_page():
    cut = pd.home_page_url
    assert cut("https://watcoodisha.nic.in/assets/pdf/EOI-962.pdf") == "https://watcoodisha.nic.in/"
    assert cut("https://x.org/a/b/c") == "https://x.org/"
    assert cut("https://x.org/page?id=3") == "https://x.org/"
    assert cut(BWSSB_URL) == BWSSB_URL  # one short path such as /en is a home page
    assert cut("https://x.org") == "https://x.org"
    assert cut(BMTC_HOST) == f"https://{BMTC_HOST}"  # a domain read as plain text


def test_discovery_accepts_plain_addresses_and_objects_and_drops_the_rest():
    item = pd.Discovered(
        id="A",
        name="A",
        candidate_websites=["https://a.in", {"url": "https://b.in", "seen_in": "x"}, {"seen_in": "?"}, 5, ""],
    )
    assert [s.url for s in item.candidate_websites] == ["https://a.in", "https://b.in"]
    assert pd.Discovered(id="A", name="A").candidate_websites == []  # an older reply has none


# ---- found and checked in the discovery step, free, on saved pages -------------------------------------


def test_the_discovered_home_page_is_checked_by_our_own_code(monkeypatch):
    services, run = fake_world(monkeypatch, {"bwssb.karnataka.gov.in": "bwssb"})
    p = agency("BWSSB")
    wikipedia = "https://en.wikipedia.org/wiki/Bangalore_Water_Supply_and_Sewerage_Board"
    pdf = "https://bwssb.karnataka.gov.in/assets/x.pdf"  # cut back to the host root: same host, skipped
    checks = pd.check_candidates(
        services, run, p, [wikipedia, BWSSB_URL, pdf], {BWSSB_URL}, []
    )
    best, _ = pd.set_website(p, checks)
    assert best is not None and p.official_website == BWSSB_URL
    assert p.website_status == "confirmed"  # gov address + the name on the page
    assert [c.url for c in p.other_websites] == ["https://en.wikipedia.org/"]  # cut to its root, score 0: never chosen
    assert p.other_websites[0].score == 0


def test_a_domain_seen_only_as_text_is_a_lead_and_stays_proposed_without_proof(monkeypatch):
    services, run = fake_world(monkeypatch, {BMTC_HOST: "bmtc"})
    p = agency("BMTC")
    checks = pd.check_candidates(services, run, p, [BMTC_HOST], set(), [])  # no tool returned it
    assert checks[0].lead and checks[0].url == f"https://{BMTC_HOST}"
    set_ = pd.set_website(p, checks)
    assert p.official_website and set_[0] is not None
    # on a .gov.in address with the name in the page: our own check passes, the lead is not what counts
    assert p.website_status == "confirmed"


def test_a_site_that_does_not_open_is_not_chosen(monkeypatch):
    services, run = fake_world(monkeypatch, {})
    p = agency("BWSSB")
    checks = pd.check_candidates(services, run, p, [BWSSB_URL], {BWSSB_URL}, [])
    best, _ = pd.set_website(p, checks)
    assert p.website_status in ("", "proposed")
    assert best is None or p.website_status == "proposed"


def test_a_confirmed_site_from_discovery_is_kept_and_the_profiler_is_told(monkeypatch):
    p = agency("BWSSB", official_website=BWSSB_URL, website_status="confirmed")
    assert "already confirmed" in pd._site_line(p) and BWSSB_URL in pd._site_line(p)
    p.website_status = "proposed"
    assert "proposed so far" in pd._site_line(p)
    assert pd._site_line(agency("BWSSB")) == ""


def test_a_person_confirmed_site_stays_confirmed_when_the_profiler_checks_again(monkeypatch):
    services, run = fake_world(monkeypatch, {"comprehensiveregiontransport.in": "crut"})
    site = "https://www.comprehensiveregiontransport.in/"
    p = agency("CRUT")
    linked = ("https://odisha.gov.in/links", "Useful sites: https://www.comprehensiveregiontransport.in/")
    first = pd.check_candidates(services, run, p, [site], {site}, [linked])  # linked, but not by name
    pd.set_website(p, first)
    assert p.website_status == "proposed"  # no gov page names it
    best, _ = pd.set_website(p, first, earlier_site=site, earlier_status="confirmed")
    assert p.website_status == "confirmed"  # a person confirmed it before


# ---- nothing from a proposed site is used for answers --------------------------------------------------


def src(pid, url, *, use=True, human=False, notes="", status="Verified"):
    return Source(
        parastatal_id=pid,
        title=url,
        url=url,
        use_for_answers=use,
        human_verified=human,
        notes=notes,
        verification_status=status,
    )


def test_a_proposed_non_gov_site_is_never_given_to_the_finder():
    assert finder_domains(agency("CRUT", official_website="https://crut.org/", website_status="proposed")) == set()
    assert finder_domains(agency("CRUT", official_website="https://crut.org/", website_status="confirmed")) == {"crut.org"}


def test_rows_on_a_proposed_non_gov_site_are_set_to_no_and_a_gov_site_gets_a_confirm_note():
    crut = agency("CRUT", official_website="https://www.crut.org/", website_status="proposed")
    bda = agency("BDA", official_website="https://bda.gov.in/", website_status="proposed")
    rows = [
        src("CRUT", "https://www.crut.org/about"),
        src("CRUT", "https://crut.org/doc.pdf", human=True),  # a person verified it: kept
        src("CRUT", "https://odishatransport.gov.in/crut-act.pdf"),  # not on the proposed site
        src("BDA", "https://bda.gov.in/rules.pdf"),
        src("ALL", "https://crut.org/shared", use=True),
    ]
    out, issues, counts = website_rule.apply_website_rule([crut, bda], rows)
    assert counts == {"forced_no": 1, "confirm": 1, "freed": 0}
    assert not out[0].use_for_answers and website_rule.NON_GOV_NOTE in out[0].notes
    assert out[1].use_for_answers and out[1].notes == ""  # human-verified keeps the person's decision
    assert out[2].use_for_answers and out[2].notes == ""
    assert out[3].use_for_answers  # a gov host keeps Use for Answers ...
    assert website_rule.needs_confirm(out[3]) and "check it is the right agency" in out[3].notes  # ... with CONFIRM
    assert out[4].use_for_answers  # not attached to one agency
    assert {i.ref for i in issues} == {"CRUT", "BDA"}


def test_the_rule_is_applied_again_without_piling_up_notes_and_a_confirmed_site_frees_its_rows():
    crut = agency("CRUT", official_website="https://crut.org/", website_status="proposed")
    once, _, _ = website_rule.apply_website_rule([crut], [src("CRUT", "https://crut.org/a")])
    twice, _, counts = website_rule.apply_website_rule([crut], once)
    assert twice[0].notes.count(website_rule.NON_GOV_NOTE) == 1 and counts["forced_no"] == 0
    crut.website_status = "confirmed"
    freed, _, counts = website_rule.apply_website_rule([crut], twice)
    assert freed[0].use_for_answers and freed[0].notes == "" and counts["freed"] == 1


def test_an_agency_without_a_website_or_with_a_confirmed_one_is_untouched():
    rows = [src("A", "https://a.in/x"), src("B", "https://b.in/x")]
    a, b = agency("A"), agency("B", official_website="https://b.in/", website_status="confirmed")
    out, issues, counts = website_rule.apply_website_rule([a, b], rows)
    assert [s.use_for_answers for s in out] == [True, True] and not issues and not any(counts.values())


# ---- the review screen: tick box and address box ---------------------------------------------------------


def test_a_ticked_website_is_confirmed_and_logged(monkeypatch):
    services, run = fake_world(monkeypatch, {})
    p = agency("CRUT", official_website="https://crut.org/", website_status="proposed",
               website_check=WebsiteCheck(url="https://crut.org/", score=40))
    out, issues = website_review.apply_website_choices(
        services, run, [p], {"CRUT": {"website": "https://crut.org/", "confirmed": True}}
    )
    assert out[0].website_status == "confirmed" and out[0].official_website == "https://crut.org/"
    assert website_review.BY_PERSON in out[0].website_check.reasons
    assert p.website_status == "proposed"  # the input is not changed
    assert any("website confirmed by a person" in i.message and i.phase == "parastatal_checks" for i in issues)


def test_a_corrected_address_is_checked_and_confirmed_with_the_tick(monkeypatch):
    services, run = fake_world(monkeypatch, {"crut.org": "crut"})
    old = WebsiteCheck(url="https://wrong.in/", score=5)
    p = agency("CRUT", official_website="https://wrong.in/", website_status="proposed", website_check=old)
    out, _ = website_review.apply_website_choices(
        services, run, [p], {"CRUT": {"website": "crut.org", "confirmed": True}}
    )
    assert out[0].official_website == "https://crut.org" and out[0].website_status == "confirmed"
    assert out[0].other_websites[0].url == "https://wrong.in/"  # the earlier site is kept as a note


def test_a_corrected_address_without_the_tick_follows_the_website_rules(monkeypatch):
    services, run = fake_world(monkeypatch, {"crut.org": "crut"})
    p = agency("CRUT", official_website="https://wrong.in/", website_status="proposed")
    out, _ = website_review.apply_website_choices(
        services, run, [p], {"CRUT": {"website": "https://crut.org/", "confirmed": False}}
    )
    assert out[0].official_website == "https://crut.org/" and out[0].website_status == "proposed"


def test_a_ticked_address_that_does_not_open_stays_proposed_with_a_message(monkeypatch):
    services, run = fake_world(monkeypatch, {})
    p = agency("CRUT", official_website="https://wrong.in/", website_status="proposed")
    out, issues = website_review.apply_website_choices(
        services, run, [p], {"CRUT": {"website": "https://typo.in/", "confirmed": True}}
    )
    assert out[0].website_status == "proposed" and out[0].official_website == "https://typo.in/"
    assert any("could not be opened" in i.message for i in issues)


def test_something_that_is_not_a_web_address_is_ignored(monkeypatch):
    services, run = fake_world(monkeypatch, {})
    p = agency("CRUT", official_website="https://crut.org/", website_status="proposed")
    out, issues = website_review.apply_website_choices(
        services, run, [p], {"CRUT": {"website": "not an address", "confirmed": False}}
    )
    assert out[0].official_website == "https://crut.org/" and out[0].website_status == "proposed"
    assert any("not a web address" in i.message for i in issues)


def test_an_agency_with_no_choice_is_left_alone(monkeypatch):
    services, run = fake_world(monkeypatch, {})
    p = agency("CRUT", official_website="https://crut.org/", website_status="proposed")
    out, issues = website_review.apply_website_choices(services, run, [p], {})
    assert out == [p] and not issues
    out, _ = website_review.apply_website_choices(services, run, [p], {"CRUT": "junk"})
    assert out == [p]


def test_the_review_screen_groups_proposed_websites_with_the_reason():
    proposed = {
        "id": "CRUT",
        "official_website": "https://crut.org/",
        "website_status": "proposed",
        "website_check": {"url": "https://crut.org/", "score": 40, "band": "Not confirmed",
                          "status_reason": "no government page names the agency next to the link"},
    }
    confirmed = {"id": "BWSSB", "official_website": BWSSB_URL, "website_status": "confirmed"}
    none = {"id": "BMTC", "official_website": "", "website_status": ""}
    assert [review_websites.needs_check(p) for p in (proposed, confirmed, none)] == [True, False, True]
    assert "no government page names" in review_websites.reason(proposed).lower()
    assert review_websites.reason(none) == review_websites.NO_SITE
    # only what a person changed comes back
    assert review_websites.choice(proposed, "https://crut.org", False) is None
    assert review_websites.choice(proposed, "https://crut.org/", True) == {"website": "https://crut.org/", "confirmed": True}
    assert review_websites.choice(none, "https://bmtc.in", False) == {"website": "https://bmtc.in", "confirmed": False}


def test_the_site_rule_does_not_import_the_eval_code():
    for name in ("website_rule", "website_review", "parastatal_discovery"):
        text = (Path(__file__).parents[1] / "src" / "asics_agent" / "agents" / f"{name}.py").read_text()
        assert "eval_" not in text.replace("eval_ ", "")


# ---- through the whole Step 1 graph (practice city, scripted AI) ---------------------------------------


def test_step1_checks_the_home_pages_discovery_offers_and_the_proposed_one_feeds_no_answers(
    run_steps, monkeypatch
):
    seen = {"calls": []}
    real = pd.call_json
    offered = "https://offered-by-discovery.example.org/"

    def with_sites(*args, **kwargs):
        reply, urls, rejected = real(*args, **kwargs)
        if isinstance(reply, pd.DiscoverReply):
            for item in reply.parastatals:
                item.candidate_websites = [pd.DiscoveredSite(url=offered, seen_in="text only: a snippet")]
            seen["calls"].append("discover")
        return reply, urls, rejected

    monkeypatch.setattr(pd, "call_json", with_sites)
    result = run_steps("sources")
    by_id = {p.id: p for p in result["parastatals"]}
    assert by_id  # the graph ran to the end
    for p in by_id.values():
        # a proposed (or unproved) website never leaves a row that answers may use on a non-gov host
        if p.website_status == "proposed":
            rows = [s for s in result["final_sources"] if s.parastatal_id == p.id]
            for s in rows:
                if website_rule.on_site(s.url, p.official_website) and not s.human_verified:
                    from asics_agent.agents.common import is_official

                    assert is_official(s.url) or not s.use_for_answers
