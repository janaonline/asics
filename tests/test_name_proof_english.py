"""The agency-name proof falls back to the site's English pages; place-name aliases; India Code's new
address; the QA wording for a home page from the register or our own check.

Offline: saved pages (trimmed copies of the Bengaluru clean-run pages: title, headings, footer and owner
block are the real ones) and fake pages. No model, no network.
"""

import json
from pathlib import Path

import httpx

from asics_agent.agents.final_qa import qa_sources
from asics_agent.links import trust
from asics_agent.links.accessibility import INDIA_CODE_MOVED, check_url, is_india_code, site_of
from asics_agent.links.english_page import english_links, english_pages_for, saved_english_pages
from asics_agent.links.trust import names_agency, rate_website
from asics_agent.models import AccessCheck, Source

FIX = Path(__file__).parent / "fixtures" / "websites" / "bengaluru_clean_run"
BWSSB = ("BWSSB", "Bangalore Water Supply and Sewerage Board", "https://bwssb.karnataka.gov.in/")
BMTC = ("BMTC", "Bangalore Metropolitan Transport Corporation", "https://mybmtc.karnataka.gov.in")


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _saved(stem: str, url: str) -> AccessCheck:
    return AccessCheck(
        url=url,
        verification_status="Verified",
        snapshot_path=str(FIX / f"{stem}.html"),
        content_path=str(FIX / f"{stem}.txt"),
    )


def _rate(case, stem, english=None, url=None):
    pid, name, home = case
    return rate_website(
        url or home,
        _saved(stem, url or home),
        pid,
        name,
        [],
        city="Bengaluru",
        english_pages=english,
    )


def _fake_cache(tmp_path: Path, pages: dict[str, str]) -> Path:
    """A shared cache holding the given {url: html} pages, in the real layout."""
    for i, (url, html) in enumerate(pages.items()):
        folder = tmp_path / "fetch" / f"key{i}"
        folder.mkdir(parents=True)
        (folder / f"h{i}.html").write_text(html, encoding="utf-8")
        (folder / "meta.json").write_text(
            json.dumps({"url": url, "final_url": url, "hash": f"h{i}", "snapshot_ext": ".html"})
        )
    return tmp_path


# ---- the Kannada home pages --------------------------------------------------------------------------


def test_the_kannada_home_pages_alone_stay_proposed():
    for case, stem in ((BWSSB, "bwssb_kn"), (BMTC, "bmtc_kn")):
        r = _rate(case, stem)
        assert r.score >= 70 and not r.name_proof and r.status == "proposed"
        assert "name is not in the page title" in r.status_reason


def test_bmtc_kannada_home_confirms_through_a_fetched_english_page_with_no_tick():
    fetched = []

    def fetch(url):
        fetched.append(url)
        return _read("bmtc_en.html")

    pid, name, home = BMTC
    english = english_pages_for(home, _read("bmtc_kn.html"), None, fetch)
    r = _rate(BMTC, "bmtc_kn", english)
    assert r.name_proof and r.status == "confirmed" and r.status_reason == ""
    assert fetched == ["https://mybmtc.karnataka.gov.in/en"]  # the site's own English link
    assert r.name_proof_page == "https://mybmtc.karnataka.gov.in/en"
    assert any("Name proof:" in x and "/en" in x for x in r.reasons)


def test_bwssb_kannada_home_confirms_through_a_saved_english_page_without_any_fetch(tmp_path):
    root = _fake_cache(
        tmp_path,
        {"https://bwssb.karnataka.gov.in/info-1/About+BWSSB/en": _read("bwssb_en_about.html")},
    )
    pid, name, home = BWSSB

    def no_fetch(url):
        raise AssertionError("a saved English page proves the name: nothing is fetched")

    english = english_pages_for(home, _read("bwssb_kn.html"), root, no_fetch)
    r = _rate(BWSSB, "bwssb_kn", english)
    assert r.name_proof and r.status == "confirmed"
    assert r.name_proof_page.endswith("/About+BWSSB/en")


def test_the_owner_line_counts_as_a_name_place():
    html = (
        "<html><head><title>ಮುಖಪುಟ</title></head><body><div class='contentOwner'><p>Content Owned and "
        "maintained by: Bengaluru Water Supply and Sewerage Board, Government</p></div></body></html>"
    )
    assert names_agency(trust._proof_text(html, ""), BWSSB[1], "BWSSB", (), "Bengaluru", "")


def test_a_site_with_no_english_proof_anywhere_stays_proposed(tmp_path):
    other = "<html><head><title>Home | Some Other Authority</title></head><body>x</body></html>"
    root = _fake_cache(tmp_path, {"https://bwssb.karnataka.gov.in/x/en": other})
    pid, name, home = BWSSB
    english = english_pages_for(home, _read("bwssb_kn.html"), root, lambda url: other)
    r = _rate(BWSSB, "bwssb_kn", english)
    assert not r.name_proof and r.status == "proposed" and r.name_proof_page == ""


def test_only_pages_of_the_same_host_count():
    other_host = _read("bmtc_en.html")  # names BMTC, but it is another site's page
    r = _rate(BMTC, "bmtc_kn", lambda: [("https://elsewhere.karnataka.gov.in/en", other_host)])
    assert not r.name_proof and r.status == "proposed"
    assert english_links("https://a.gov.in/", '<a href="https://b.gov.in/en">English</a>') == []


def test_a_site_that_is_not_gov_in_stays_proposed_even_with_english_proof():
    url = "https://mybmtc.example.org"
    english = lambda: [("https://mybmtc.example.org/en", _read("bmtc_en.html"))]  # noqa: E731
    r = rate_website(
        url, _saved("bmtc_kn", url), BMTC[0], BMTC[1], [], city="Bengaluru", english_pages=english
    )
    assert r.name_proof and r.status == "proposed"
    assert "not on a gov.in / nic.in address" in r.status_reason


def test_saved_english_pages_are_found_by_host(tmp_path):
    root = _fake_cache(
        tmp_path,
        {
            "https://bwssb.karnataka.gov.in/31/About/en": "<html>a</html>",
            "https://bwssb.karnataka.gov.in/31/About/kn": "<html>b</html>",
            "https://other.gov.in/en": "<html>c</html>",
        },
    )
    assert [u for u, _ in saved_english_pages(root, "bwssb.karnataka.gov.in")] == [
        "https://bwssb.karnataka.gov.in/31/About/en"
    ]


# ---- place-name aliases ------------------------------------------------------------------------------


def test_the_alias_file_loads_with_the_old_and_the_new_pairs():
    pairs = trust.load_spellings()
    assert pairs["bengaluru"] == "bangalore" and pairs["bombay"] == "mumbai"
    assert pairs["bhubaneshwar"] == "bhubaneswar"
    for old, new in (
        ("madras", "chennai"),
        ("calcutta", "kolkata"),
        ("poona", "pune"),
        ("baroda", "vadodara"),
        ("trivandrum", "thiruvananthapuram"),
        ("cochin", "kochi"),
        ("gurgaon", "gurugram"),
    ):
        assert pairs[old] == new


def test_old_and_new_city_names_match_each_other():
    check = lambda text, name: names_agency(text, name, "XYZ", (), "")  # noqa: E731
    assert check("Bengaluru Water Supply and Sewerage Board", "Bangalore Water Supply Board")
    assert check("Chennai Metropolitan Water Board", "Madras Metropolitan Water Board")
    assert check("Kolkata Port Trust", "Calcutta Port Trust")
    assert check("Pune Municipal Transport", "Poona Municipal Transport")
    assert not check("Mumbai Port Trust", "Chennai Port Trust")


def test_a_missing_alias_file_falls_back_to_the_old_pairs(tmp_path):
    pairs = trust.load_spellings.__wrapped__(tmp_path / "nope.yaml")
    assert pairs["bengaluru"] == "bangalore"


# ---- India Code --------------------------------------------------------------------------------------

ACT = (
    "<html><body>"
    + "<p>Section 12 of the Act: the Board shall keep accounts for the year.</p>" * 120
)
ACT += "</body></html>"
OLD = "https://www.indiacode.nic.in/bitstream/123456789/7903/1/12_of_1976.pdf"


def _india_client(final_url: str, body: str = ACT):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host.endswith("indiacode.nic.in"):
            return httpx.Response(301, headers={"location": final_url})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_both_india_code_addresses_are_one_site():
    assert is_india_code("https://indiacode.gov.in/x") and is_india_code(OLD)
    assert is_india_code("https://www.indiacode.gov.in/x")
    assert site_of("https://indiacode.gov.in/") == site_of("https://www.indiacode.nic.in/")
    assert not is_india_code("https://notindiacode.example.com/")


def test_a_redirect_to_indiacode_gov_in_with_the_act_is_not_a_different_site(tmp_path):
    new = "https://indiacode.gov.in/bitstream/123456789/7903/1/12_of_1976.pdf"
    check = check_url(OLD, _india_client(new), tmp_path, "ua")
    assert "different site" not in " ".join(check.reasons)
    assert (
        check.verification_status == "Verified"
    )  # the content check (800+ words, sections) passed


def test_the_content_check_is_still_the_gate_after_the_move(tmp_path):
    new = "https://indiacode.gov.in/bitstream/123456789/7903/1/12_of_1976.pdf"
    short = "<html><body>" + "<p>Handle record metadata only</p>" * 20 + "</body></html>"
    check = check_url(OLD, _india_client(new, short), tmp_path, "ua")
    assert check.verification_status != "Verified"


def test_a_redirect_to_the_india_code_home_page_stays_unverified_with_the_new_note(tmp_path):
    check = check_url(OLD, _india_client("https://indiacode.gov.in"), tmp_path, "ua")
    assert check.verification_status == "Human Verification Required"
    assert INDIA_CODE_MOVED == "India Code moved; the Act path was not kept"
    assert INDIA_CODE_MOVED in " ".join(check.reasons)


def test_other_redirects_are_still_a_different_site(tmp_path):
    check = check_url(OLD, _india_client("https://somewhere-else.in/"), tmp_path, "ua")
    assert "Redirects to a different site" in " ".join(check.reasons)


# ---- QA wording --------------------------------------------------------------------------------------


def _row(provenance, url="https://mybmtc.karnataka.gov.in"):
    return Source(
        citation_id="BMTC-01",
        parastatal_id="BMTC",
        title="BMTC official website",
        url=url,
        provenance=provenance,
        checked_at="2026-12-21T10:00:00",
        verification_status="Verified",
    )


def test_a_home_page_from_the_register_or_our_check_is_not_called_made_up():
    msgs = [i.message for i in qa_sources([_row("website_check")], set())]
    assert "This website came from the register or our own check, not a search. Confirm it." in msgs
    assert not any("made up" in m for m in msgs)


def test_a_real_search_find_keeps_the_old_message():
    msgs = [i.message for i in qa_sources([_row("web_search")], set())]
    assert any("may be made up" in m for m in msgs)


def test_a_home_page_that_a_search_returned_gets_no_message():
    url = "https://mybmtc.karnataka.gov.in"
    assert not [
        i for i in qa_sources([_row("website_check", url)], {url}) if "website" in i.message
    ]
