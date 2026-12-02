"""The corroboration check for a crawl that is COMPLETE WITH GAPS, the page content that is sent to the model,
and the cache prune script's dry run. Local site only; no model, no real network."""

import dataclasses

import httpx
import pytest

from asics_agent.config import get_settings
from asics_agent.crawl import corroborate, native, pages, run
from asics_agent.crawl.crawler import CrawlConfig
from asics_agent.crawl.state import CrawlState
from asics_agent.links import accessibility, fetch_chain
from tests.localsite import Reply, Site, html, serve

UA = "test-agent ASICS-link-check/1.0"
SEARCH = '<form method="get" action="/search"><input type="text" name="q"></form>'


@pytest.fixture(autouse=True)
def clean_state():
    accessibility._robots_cache.clear()
    fetch_chain._slots.clear()
    fetch_chain.CLOCK.begin()
    yield


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(
        get_settings(),
        staged_fetch=False,
        outputs_dir=tmp_path,
        outputs_root=tmp_path,
        user_agent=UA,
    )


def site_with_gaps():
    home = html("Home", [("/grievance", "Grievance")]).replace("<nav>", f"{SEARCH}<nav>")
    return Site(
        {"/": home, "/grievance": html("Grievance"), "/search": html("Results", menu=False)}
    )


def crawl(site, tmp_path, settings, **kw):
    client = httpx.Client(headers={"User-Agent": UA})
    fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
    return run.crawl_agency(settings, tmp_path, "AGY", site.base + "/", set(), fetch, client=client,
                            config=CrawlConfig(workers=1, saturation=100), **kw)  # fmt: skip


def test_a_missing_type_is_not_corroborated_while_the_web_search_has_not_run(tmp_path, settings):
    with serve(site_with_gaps()) as site:
        result, db = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.with_gaps and "rti_s4" in cov.priority_missing
    c = cov.corroboration["rti_s4"]
    assert c["sitemap"] == [] and c["site_search"] == "searched"
    assert c["web_search"].startswith("not run") and not c["passed"]
    assert cov.corroborated == [] and "corroborated: none" in cov.note()


def test_a_missing_type_passes_when_nothing_turns_up_anywhere_including_the_web_search(
    tmp_path, settings
):
    asked = []

    def web(domain, terms):
        asked.append((domain, terms))
        return []

    with serve(site_with_gaps()) as site:
        result, _ = crawl(site, tmp_path, settings, web_search=web)
    cov = result.coverage
    assert cov.corroborated and set(cov.corroborated) == set(cov.priority_missing)
    assert asked and all(
        d.startswith("127.0.0.1") for d, _ in asked
    )  # restricted to the agency's own domain
    assert "right to information" in [t for _, t in asked]  # the page type's own terms
    assert f"corroborated: {', '.join(cov.corroborated)}" in cov.note()


def test_a_page_the_check_finds_is_read_and_closes_the_gap(tmp_path, settings):
    site = site_with_gaps()
    site.pages["/search"] = Reply(
        html("Results", [("/disclosures/rti-manual", "RTI Manual")], menu=False)
    )
    site.pages["/disclosures/rti-manual"] = Reply(html("RTI manual", menu=False))
    with serve(site) as s:
        result, db = crawl(s, tmp_path, settings, web_search=lambda d, t: [])
    cov = result.coverage
    assert "rti_s4" not in cov.priority_missing  # found by the site's own search, then read
    page = db.page(fetch_chain.norm_key(s.base + "/disclosures/rti-manual"))
    assert page.status == "done" and page.seed == "corroboration"


def test_the_sitemap_listing_a_missing_type_blocks_corroboration(tmp_path, settings):
    site = site_with_gaps()
    with serve(site) as s:
        s.pages["/sitemap.xml"] = Reply(
            f"<urlset><url><loc>{s.base}/documents/annual-report-2023.pdf</loc></url></urlset>",
            ctype="application/xml",
        )
        result, _ = crawl(s, tmp_path, settings, web_search=lambda d, t: [])
    c = result.coverage.corroboration.get("finance_budget")
    # the sitemap lists an annual report the menu never linked: it was queued and tried (the file is absent
    # here, so the type is still missing), and a type the sitemap lists is never "corroborated" as absent
    assert c is None or (c["sitemap"] and not c["passed"])


def test_needs_attention_lines_name_each_check():
    lines = corroborate.lines(
        {"rti_s4": {"sitemap": [], "site_search": "no search form", "site_search_found": [],
                    "web_search": "not run (no search tool in this run)", "web_search_found": [], "passed": False}}
    )  # fmt: skip
    assert (
        "NOT corroborated" in lines[0]
        and "sitemap/robots.txt" in lines[0]
        and "site search: no search form" in lines[0]
    )


# -- the page content sent for the model: menus and navigation removed ---------------------------------------
def test_main_text_drops_menus_navigation_headers_and_footers():
    page = (
        "<html><body><header>Skip to main content Language</header>"
        '<nav><a href="/">Home</a><a href="/about">About</a></nav><div class="sidebar-menu">Quick links</div>'
        "<main><h1>Citizens charter</h1><p>We answer complaints within seven days.</p></main>"
        "<footer>Copyright Policy Visitors 12345</footer></body></html>"
    )
    text = pages.main_text(page)
    assert text == "Citizens charter We answer complaints within seven days."


def test_main_text_without_a_main_element_still_drops_navigation():
    page = '<body><ul class="navbar"><li>Home</li><li>Contact</li></ul><div><p>Tariff for connections.</p></div></body>'
    assert pages.main_text(page) == "Tariff for connections."


def test_the_model_batch_sends_the_title_and_main_content_not_the_menu(tmp_path):
    snap = tmp_path / "p.html"
    snap.write_text(
        "<body><nav>Home Departments Gallery Contact</nav><main>ಬಸ್ ದರಗಳು ವಿವರ</main></body>"
    )
    db = CrawlState(tmp_path / "c.db")
    from asics_agent.crawl.state import Page

    db.add(Page(key="k", url="https://a.example/x", anchor="ದರ", title="Fares", status="done", non_english=1,
                snapshot_path=str(snap)))  # fmt: skip
    (item,) = native.candidates(db)
    assert item.first_lines == "ಬಸ್ ದರಗಳು ವಿವರ" and "Departments" not in native.request_text([item])


def test_a_model_reply_with_thinking_blocks_is_parsed():
    items = [native.Item(1, "k", "u", "a", "t", "x")]
    reply = [
        {"type": "thinking", "thinking": "..."},
        {"type": "text", "text": '{"results":[{"id":1,"types":["services","nonsense"]}]}'},
    ]
    assert native.parse(native.reply_text(reply), items) == {"k": ["services"]}


# -- the prune script is a dry run unless told otherwise ------------------------------------------------------
def test_cache_prune_reports_and_deletes_nothing_by_default(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, "scripts")
    import cache_prune

    from asics_agent.crawl.state import Page
    from asics_agent.links.shared_cache import folder_for

    cache = tmp_path / "_cache"
    crawl_dir = tmp_path / "crawl" / "City" / "crawl"
    db = CrawlState(crawl_dir / "AGY.db")
    keep = Page(key=fetch_chain.norm_key("https://a.example/rti"), url="https://a.example/rti", status="done",
                page_types="rti_s4", link_types="rti_s4")  # fmt: skip
    drop = Page(
        key=fetch_chain.norm_key("https://a.example/gallery"),
        url="https://a.example/gallery",
        status="done",
    )
    scan = Page(
        key=fetch_chain.norm_key("https://a.example/x.pdf"),
        url="https://a.example/x.pdf",
        status="scan",
        fmt="scanned PDF",
    )
    for p in (keep, drop, scan):
        db.add(p)
        folder = folder_for(cache, p.url)
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text("{}")
        (folder / "abc.txt").write_text("text")
        (folder / "abc.html").write_text("<p>x</p>" * 100)
        if p is scan:
            (folder / "original.pdf").write_bytes(b"0" * 5000)
    db.close()
    found = cache_prune.candidates(cache, [tmp_path / "crawl"], protected=set())
    names = {(f.parent.name, f.name) for f, _, _ in found}
    assert (folder_for(cache, drop.url).name, "abc.html") in names
    assert (folder_for(cache, scan.url).name, "original.pdf") in names
    assert not any(
        n == folder_for(cache, keep.url).name for n, _ in names
    )  # a topic page keeps its copy
    assert not any(n in ("abc.txt", "meta.json") for _, n in names)  # text and metadata always stay
    cited = cache_prune.candidates(cache, [tmp_path / "crawl"], protected={drop.key})
    assert (folder_for(cache, drop.url).name, "abc.html") not in {
        (f.parent.name, f.name) for f, _, _ in cited
    }
    assert all(f.exists() for f, _, _ in found)  # candidates() deletes nothing
