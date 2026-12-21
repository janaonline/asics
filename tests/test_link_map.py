"""The link map (crawl/link_map.py, scripts/crawl_link_map.py): every link, documents listed and not downloaded,
robots.txt kept, a time stop with its reason, a progress line, the confirmed websites of a run. A web site on the
loopback; no real network, no model."""

import dataclasses
import gzip
import itertools
import json
from pathlib import Path

import httpx
import pytest
from openpyxl import Workbook

from asics_agent.config import get_settings
from asics_agent.crawl import link_map, seeds
from asics_agent.links import accessibility, fetch_chain
from tests.localsite import Reply, Site, html, serve

UA = "test-agent ASICS-link-check/1.0"


@pytest.fixture(autouse=True)
def clean_state():
    accessibility._robots_cache.clear()
    fetch_chain._slots.clear()
    fetch_chain.CLOCK.begin()
    yield


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(
        get_settings(), staged_fetch=False, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA
    )


def agency(tmp_path, base):
    folder = tmp_path / "Parastatal" / "cities" / "Testville"
    folder.mkdir(parents=True)
    return link_map.MapAgency("TST", "Test Board", base + "/", "Testville", folder)


def site_pages():
    return {
        "/": html("Home", [("/about", "About the Board"), ("/rti", "Right to Information"), ("/annual.pdf", "Annual report"), ("/kn", "ಕನ್ನಡ ಪುಟ"), ("/secret", "Private")]),
        "/about": html("About", [("/deep1", "Deeper")], menu=False),
        "/rti": html("RTI", [("/budget.pdf", "Budget")]),
        "/kn": html("Kannada page"),
        "/deep1": html("Deep one", [("/deep2", "Deepest")], menu=False),
        "/deep2": html("Deep two", menu=False),
        "/in-sitemap": html("Only in the sitemap"),
        "/annual.pdf": Reply(b"%PDF-1.4 not really", ctype="application/pdf"),
        "/budget.pdf": Reply(b"%PDF-1.4 not really", ctype="application/pdf"),
        "/secret": html("Secret"),
    }


def run_map(tmp_path, settings, site, **kw):
    lines: list[str] = []
    client = httpx.Client(headers={"User-Agent": UA})
    a = agency(tmp_path, site.base)
    doc = link_map.crawl_link_map(
        settings, a, client=client, cache_dir=tmp_path / "pages", progress=lines.append, sleep=lambda s: None, **kw
    )
    return doc, a, lines


def by_path(doc):
    """{"/path": row}; the home page is "/"."""
    return {"/" + r["url"].split("/", 3)[-1]: r for r in doc["links"]}


def test_the_map_lists_every_link_and_writes_the_file(tmp_path, settings):
    site = Site(site_pages())
    with serve(site):
        site.pages["/sitemap.xml.gz"] = Reply(
            gzip.compress(f"<urlset><url><loc>{site.base}/in-sitemap</loc></url></urlset>".encode()), ctype="application/gzip"
        )
        site.robots = f"User-agent: *\nDisallow: /secret\nSitemap: {site.base}/sitemap.xml.gz\n"
        doc, a, lines = run_map(tmp_path, settings, site)
    rows = by_path(doc)
    assert {"/", "/about", "/rti", "/kn", "/deep1", "/deep2", "/annual.pdf", "/budget.pdf", "/secret", "/in-sitemap"} <= set(rows)
    assert doc["stop_reason"] == "queue exhausted" and doc["complete"] and doc["links_seen"] == len(doc["links"])
    assert rows["/deep2"]["depth"] == 3 and rows["/deep2"]["parent"].endswith("/deep1")
    assert rows["/about"]["anchor"] == "About the Board" and rows["/about"]["in_menu"] and not rows["/deep1"]["in_menu"]
    assert rows["/kn"]["language"] == "kannada" and rows["/about"]["language"] == "english"
    assert rows["/in-sitemap"]["found_by"] == "robots" and doc["sitemap_urls"] == 1  # a compressed sitemap is read
    path = link_map.map_path(a.folder, "TST")
    assert path == a.folder / "crawl" / "TST.map.json"
    assert json.loads(path.read_text(encoding="utf-8"))["links"][0]["url"].endswith("/")
    assert not (a.folder / "crawl" / "TST.db").exists()  # the agency's normal crawl state is not touched


def test_documents_are_listed_not_downloaded_and_robots_txt_is_kept(tmp_path, settings):
    site = Site(site_pages(), robots="User-agent: *\nDisallow: /secret\n")
    with serve(site):
        doc, _, _ = run_map(tmp_path, settings, site)
    rows = by_path(doc)
    for pdf in ("/annual.pdf", "/budget.pdf"):
        assert rows[pdf]["kind"] == "doc" and rows[pdf]["status"] == "unsupported" and "not downloaded" in rows[pdf]["detail"]
        assert pdf not in site.log and pdf not in site.heads
    assert doc["documents"] == 2
    assert "/secret" not in site.log and rows["/secret"]["status"] == "skipped"  # listed, never asked for


def test_the_time_stop_is_written_in_the_file_and_the_progress_line_shows_pages_and_links(tmp_path, settings):
    ticks = itertools.count()
    site = Site(site_pages())
    with serve(site):
        doc, a, lines = run_map(tmp_path, settings, site, minutes=2.0, clock=lambda: next(ticks) * 20.0, progress_every=60.0)
    assert "time cap of 2 minutes" in doc["stop_reason"] and doc["complete"] is False
    assert json.loads(link_map.map_path(a.folder, "TST").read_text(encoding="utf-8"))["stop_reason"] == doc["stop_reason"]
    progress = [x for x in lines if "pages read" in x]
    assert progress and all("[TST]" in x and "links seen" in x and "min:" in x for x in progress)
    assert doc["links_seen"] >= 2  # what was met before the stop is kept


def test_the_caps_are_lifted_but_the_depth_and_time_stop_remain():
    c = link_map.link_map_config()
    assert c.link_map and c.workers == 2 and c.minutes == 120.0 and c.depth == 8
    assert min(c.pages, c.attempts, c.host_requests, c.pager_per_list, c.pager_per_agency, c.saturation, c.priority_pages) >= 10**9


def test_a_sitemap_over_the_old_cap_is_read_whole_when_the_caps_are_lifted():
    locs = "".join(f"<url><loc>https://x.gov.in/p{i}</loc></url>" for i in range(3100))
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=f"<urlset>{locs}</urlset>") if r.url.path == "/sitemap.xml" else httpx.Response(404)))
    assert len(seeds.sitemap_seeds(client, "https://x.gov.in/", UA)) == 3000  # the default is unchanged
    assert len(seeds.sitemap_seeds(client, "https://x.gov.in/", UA, max_urls=10**6)) == 3100


def workbook(folder: Path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "Parastatals"
    ws.append(["Parastatal ID", "Parastatal Name", "Include?", "Official Website", "Website Status"])
    for r in rows:
        ws.append(r)
    wb.save(folder / "ASICS_Testville_Sources.xlsx")


def test_only_confirmed_websites_of_a_run_are_mapped(tmp_path):
    folder = tmp_path / "Parastatal" / "cities" / "Testville"
    folder.mkdir(parents=True)
    workbook(folder, [
        ["A", "Alpha", "Yes", "https://a.gov.in/", "confirmed"],
        ["B", "Beta", "Yes", "https://b.gov.in/", "proposed"],
        ["C", "Gamma", "Yes", "", "confirmed"],
        ["D", "Delta", "No", "https://d.gov.in/", "confirmed"],
    ])  # fmt: skip
    found = link_map.agencies_of_run(tmp_path)
    assert [a.id for a in found.todo] == ["A"] and found.todo[0].city == "Testville"
    reasons = {s.id: s.reason for s in found.skipped}
    assert "not confirmed" in reasons["B"] and "no website" in reasons["C"] and reasons["D"] == "not included"


def test_the_saved_clean_run_gives_its_three_confirmed_agencies():
    run = Path(__file__).resolve().parents[1] / "outputs" / "_eval_runs" / "bengaluru_20261221-144402"
    if not run.is_dir():
        pytest.skip("the saved run is not here")
    assert sorted(a.id for a in link_map.agencies_of_run(run).todo) == ["BDA", "BMTC", "BWSSB"]
