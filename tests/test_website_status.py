"""Stage 2b part 1: is a website proven to be the agency's own? (links/trust.py, agents/websites.py)

Offline, on home pages the agent saved in earlier runs (tests/fixtures/websites/). No model, no network, and
nothing from the research team's links: the expected status comes from the rules, not from any list of sites.
"""

from pathlib import Path

from openpyxl import load_workbook

from asics_agent.agents.websites import promote_finder_websites
from asics_agent.links.registry import server_tool_errors, tool_error_note
from asics_agent.links.trust import (
    names_agency,
    rate_website,
    set_status,
    website_status,
)
from asics_agent.models import AccessCheck, Issue, Parastatal, Source, WebsiteCheck
from asics_agent.sources_workbook import (
    PARASTATAL_COLUMNS,
    PARASTATALS_SHEET,
    _read_status,
    read_sources_workbook,
    write_sources_workbook,
)

FIXTURES = Path(__file__).parent / "fixtures" / "websites"

BWSSB = (
    "BWSSB",
    "Bangalore Water Supply and Sewerage Board",
    "Bengaluru",
    "https://bwssb.karnataka.gov.in/en",
    "bwssb",
)
BMTC = (
    "BMTC",
    "Bangalore Metropolitan Transport Corporation",
    "Bengaluru",
    "https://mybmtc.karnataka.gov.in/en",
    "bmtc",
)
BDA_BBSR = (
    "BDA",
    "Bhubaneswar Development Authority",
    "Bhubaneswar",
    "https://www.bda.gov.in/",
    "bda_bhubaneswar",
)
CRUT = (
    "CRUT",
    "Comprehensive Region Urban Transport (formerly Capital Region Urban Transport)",
    "Bhubaneswar",
    "https://www.comprehensiveregiontransport.in/",
    "crut",
)


def saved(folder: str, url: str) -> AccessCheck:
    return AccessCheck(
        url=url,
        verification_status="Verified",
        snapshot_path=str(FIXTURES / folder / "home.html"),
        content_path=str(FIXTURES / folder / "home.txt"),
    )


def rate(case, pages=(), url=None, folder=None):
    pid, name, city, site, fixture = case
    return rate_website(
        url or site, saved(folder or fixture, url or site), pid, name, list(pages), city=city
    )


def unopened(url):
    return AccessCheck(url=url, verification_status="Not verified", reasons=["HTTP 500."])


# ---- the six agencies, on saved pages ---------------------------------------------------------------


def test_bwssb_gov_address_and_its_name_on_the_page_is_confirmed():
    r = rate(BWSSB)
    assert (r.score, r.band, r.name_proof, r.status) == (70, "Official", True, "confirmed")


def test_bmtc_gov_address_and_its_name_on_the_page_is_confirmed():
    r = rate(BMTC)
    assert (r.score, r.name_proof, r.status) == (80, True, "confirmed")
    assert (
        "Bengaluru" in Path(FIXTURES / "bmtc" / "home.html").read_text()
    )  # the page says Bengaluru, the register Bangalore


def test_bda_bhubaneswar_has_its_name_but_scores_60_so_a_person_confirms():
    r = rate(BDA_BBSR)
    assert r.name_proof and r.band == "Probably official" and r.score < 70
    assert r.status == "proposed" and "below 70" in r.status_reason


def test_crut_is_not_on_a_government_address_so_it_is_never_confirmed_without_a_named_government_page():
    r = rate(CRUT)
    assert r.name_proof  # "Comprehensive Region Urban Transport (CRUT)" is in the page title
    assert (
        r.status == "proposed"
        and "no government page that names the agency links to it" in r.status_reason
    )


def test_bda_bengaluru_page_that_did_not_open_is_proposed_never_confirmed():
    r = rate_website(
        "https://bda.karnataka.gov.in/en",
        unopened("x"),
        "BDA",
        "Bangalore Development Authority",
        [],
        city="Bengaluru",
    )
    assert r.band == "Probably official" and not r.name_proof
    assert r.status == "proposed" and "did not open" in r.status_reason


def test_watco_page_that_did_not_open_is_proposed_never_confirmed():
    r = rate_website(
        "https://watcoodisha.nic.in/",
        unopened("x"),
        "WATCO",
        "Water Corporation of Odisha",
        [],
        city="Bhubaneswar",
    )
    assert r.status == "proposed" and not r.name_proof


# ---- the rules ------------------------------------------------------------------------------------


def test_another_agencys_page_on_the_same_state_portal_is_not_confirmed():
    """BWSSB's page rated for BMTC: same portal email, same government address, but not BMTC's name."""
    r = rate(BMTC, url="https://bwssb.karnataka.gov.in/en", folder="bwssb")
    assert r.score >= 60 and not r.name_proof and r.status == "proposed"
    assert "name is not in the page title" in r.status_reason


def test_names_agency_reads_bengaluru_as_bangalore_and_brackets_as_other_names():
    assert names_agency(
        "Bengaluru Water Supply and Sewerage Board",
        "Bangalore Water Supply and Sewerage Board",
        "BWSSB",
    )
    assert names_agency(
        "Capital Region Urban Transport", "CRUT (formerly Capital Region Urban Transport)", "X1"
    )
    assert not names_agency(
        "Karnataka Urban Water Supply and Drainage Board",
        "Bangalore Water Supply and Sewerage Board",
        "BWSSB",
    )


def test_a_short_name_alone_needs_the_city_or_the_address():
    # two cities have a BDA
    assert not names_agency(
        "BDA Bhubaneswar notices", "Bangalore Development Authority", "BDA", city="Bengaluru"
    )
    assert names_agency(
        "BDA notices",
        "Bangalore Development Authority",
        "BDA",
        city="Bengaluru",
        host="bda.karnataka.gov.in",
    )
    assert names_agency(
        "BDA Bangalore notices", "Bangalore Development Authority", "BDA", city="Bengaluru"
    )


def test_a_government_email_alone_does_not_count_as_the_name(tmp_path):
    page = "<title>Home</title><p>Contact pd.webportal@karnataka.gov.in. Government of Karnataka. Right to Information</p>"
    (tmp_path / "p.html").write_text(page)
    check = AccessCheck(
        url="x",
        verification_status="Verified",
        snapshot_path=str(tmp_path / "p.html"),
        content_path=str(tmp_path / "p.html"),
    )
    r = rate_website(
        "https://other.karnataka.gov.in/",
        check,
        "BMTC",
        "Bangalore Metropolitan Transport Corporation",
        [],
    )
    assert r.score >= 60 and not r.name_proof and r.status == "proposed"


def test_non_government_address_is_confirmed_only_with_a_government_page_that_names_the_agency():
    base = dict(
        url="https://www.example-agency.org/",
        score=80,
        band="Official",
        opens=True,
        name_proof=True,
    )
    assert set_status(WebsiteCheck(**base, named_backlink=True)).status == "confirmed"
    no_link = set_status(WebsiteCheck(**base, named_backlink=False))
    assert (
        no_link.status == "proposed"
        and "no government page that names the agency" in no_link.status_reason
    )


def test_a_government_page_that_links_without_naming_the_agency_is_not_a_named_backlink():
    host = "www.comprehensiveregiontransport.in"
    elsewhere = (
        "https://odisha.gov.in/links",
        f"Useful sites: https://{host}/ and many more. "
        + "x " * 400
        + "Capital Region Urban Transport",
    )
    naming = (
        "https://odisha.gov.in/transport",
        f"Capital Region Urban Transport (CRUT): https://{host}/",
    )
    assert not rate(CRUT, [elsewhere]).named_backlink
    assert rate(CRUT, [naming]).named_backlink
    assert not rate(
        CRUT, [("https://example.org/x", naming[1])]
    ).named_backlink  # only gov.in / nic.in pages count


def test_directory_pages_are_never_confirmed_and_never_official():
    r = rate_website(
        "https://en.wikipedia.org/wiki/BMTC",
        saved("bmtc", "x"),
        "BMTC",
        "Bangalore Metropolitan Transport Corporation",
        [],
    )
    assert r.score == 0 and r.status == "proposed"


def test_two_different_sites_that_both_pass_are_left_to_a_person():
    a = WebsiteCheck(
        url="https://a.karnataka.gov.in/", score=80, band="Official", status="confirmed"
    )
    b = WebsiteCheck(
        url="https://b.karnataka.gov.in/", score=75, band="Official", status="confirmed"
    )
    status, reason = website_status(a, [a, b])
    assert status == "proposed" and "b.karnataka.gov.in" in reason
    assert website_status(a, [a])[0] == "confirmed" and website_status(None, [])[0] == ""


# ---- step 4: the finder's website row goes back to the Parastatals sheet ------------------------------


def _row(url, **kw):
    return Source(
        parastatal_id="BMTC",
        title="Home",
        url=url,
        source_type="Official Parastatal Website",
        verification_status="Verified",
        copy_type="plain HTTP",
        **kw,
    )


def _bmtc(**kw):
    return Parastatal(
        id="BMTC",
        name="Bangalore Metropolitan Transport Corporation",
        type="public_bus_transport_operator",
        **kw,
    )


def test_the_finders_home_page_row_becomes_the_agencys_website():
    row = _row(
        "https://mybmtc.karnataka.gov.in/en",
        content_path=str(FIXTURES / "bmtc/home.txt"),
        snapshot_path=str(FIXTURES / "bmtc/home.html"),
    )
    warning = Issue(
        phase="parastatal_checks",
        severity="warning",
        ref="BMTC",
        audience="team",
        message="Bangalore Metropolitan Transport Corporation: no website could be confirmed as official. No candidate website was found.",
    )
    other = Issue(phase="links", severity="info", ref="BMTC", message="something else")
    (p,), issues = promote_finder_websites([_bmtc()], [row], [], "Bengaluru", [warning, other])
    assert p.official_website == "https://mybmtc.karnataka.gov.in/en"
    assert p.website_status == "confirmed" and p.website_check.score == 80
    assert other in issues and warning not in issues  # the stale "no website" warning is gone
    assert any("added as confirmed" in i.message for i in issues)


def test_a_website_that_is_already_set_is_never_replaced_and_unopened_rows_are_ignored():
    row = _row(
        "https://mybmtc.karnataka.gov.in/en",
        content_path=str(FIXTURES / "bmtc/home.txt"),
        snapshot_path=str(FIXTURES / "bmtc/home.html"),
    )
    kept = _bmtc(official_website="https://example.gov.in/", website_status="proposed")
    (p,), _ = promote_finder_websites([kept], [row], [], "Bengaluru", [])
    assert p.official_website == "https://example.gov.in/"
    dead = row.model_copy(update={"verification_status": "Not verified"})
    (p,), _ = promote_finder_websites([_bmtc()], [dead], [], "Bengaluru", [])
    assert p.official_website == ""
    archived = row.model_copy(update={"copy_type": "ARCHIVED 2024-02-23; stale archive"})
    (p,), _ = promote_finder_websites([_bmtc()], [archived], [], "Bengaluru", [])
    assert p.official_website == ""


# ---- the Parastatals sheet: a last column that old workbooks lack --------------------------------------


def test_website_status_is_the_last_column_and_an_old_workbook_still_loads(tmp_path):
    assert PARASTATAL_COLUMNS[-1][0] == "Website Status"
    p = _bmtc(
        official_website="https://mybmtc.karnataka.gov.in/en",
        website_status="proposed",
        website_check=WebsiteCheck(
            url="https://mybmtc.karnataka.gov.in/en", score=80, band="Official"
        ),
    )
    path = write_sources_workbook(tmp_path / "S.xlsx", "Bengaluru", [p], [], {}, {}, [])
    parastatals, _, _ = read_sources_workbook(path, tmp_path)
    assert parastatals[0].website_status == "proposed"

    # a person confirms it
    wb = load_workbook(path)
    ws = wb[PARASTATALS_SHEET]
    last = [c.value for c in ws[1]].index("Website Status") + 1
    ws.cell(row=2, column=last).value = "confirmed"
    wb.save(path)
    assert read_sources_workbook(path, tmp_path)[0][0].website_status == "confirmed"

    # an old workbook: no such column
    ws.delete_cols(last)
    wb.save(path)
    old, _, issues = read_sources_workbook(path, tmp_path)
    assert old[0].website_status == "confirmed"  # its check said "(Official)"
    assert not [i for i in issues if i.severity == "error"]
    assert (
        _read_status("", "confirmed", "") == ""
        and _read_status("https://x.gov.in/", "", "40/100 (Probably official)") == "proposed"
    )


# ---- the finder error ---------------------------------------------------------------------------------


def test_a_server_tool_error_is_read_from_the_api_result_and_explained():
    blocks = [
        {
            "type": "web_search_tool_result",
            "content": {"type": "web_search_tool_result_error", "error_code": "max_uses_exceeded"},
        },
        {
            "type": "web_fetch_tool_result",
            "content": {"type": "web_fetch_tool_error", "error_code": "url_not_allowed"},
        },
        {
            "type": "web_search_tool_result",
            "content": [{"type": "web_search_result", "url": "https://a.gov.in/"}],
        },
        {
            "type": "text",
            "text": "Server tool use limit exceeded",
        },  # the model's own words are not an API error
    ]
    assert server_tool_errors(blocks) == [
        ("web_search", "max_uses_exceeded"),
        ("web_fetch", "url_not_allowed"),
    ]
    assert "search limit" in tool_error_note("web_search", "max_uses_exceeded")
    assert "limit" not in tool_error_note("web_fetch", "url_not_allowed")


# ---- end to end on the practice city -------------------------------------------------------------------


def test_step1_records_the_status_and_the_non_government_site_stays_proposed(run_steps):
    result = run_steps("sources")
    by_id = {p.id: p for p in result["parastatals"]}
    # the practice transport site is a .org address linked from a government page
    assert by_id["STC"].website_status == "proposed"
    assert by_id["SWB"].website_status in ("proposed", "confirmed")
    ws = load_workbook(result["output_workbook"])[PARASTATALS_SHEET]
    header = [c.value for c in ws[1]]
    assert header[-1] == "Website Status"
    rows = {r[0].value: r[-1].value for r in ws.iter_rows(min_row=2)}
    assert rows["STC"] == "proposed"


def test_an_address_no_tool_returned_is_checked_as_a_lead_and_never_replaces_a_better_site(
    run_steps, monkeypatch
):
    from asics_agent.agents import parastatal_discovery as pd

    lead = "https://lead-only.example.gov.in/"
    real = pd.call_json

    def with_a_lead(*args, **kwargs):
        reply, urls, rejected = real(*args, **kwargs)
        if isinstance(reply, pd.ProfileReply):
            reply = reply.model_copy(
                update={"candidate_websites": [*reply.candidate_websites, lead]}
            )
        return reply, urls, rejected

    monkeypatch.setattr(pd, "call_json", with_a_lead)
    result = run_steps("sources")
    swb = next(p for p in result["parastatals"] if p.id == "SWB")
    others = {c.url: c for c in swb.other_websites}
    assert lead in others and others[lead].lead and others[lead].status == "proposed"
    assert swb.official_website != lead and not swb.website_check.lead
