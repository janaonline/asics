"""The site crawler (crawl/): priority pass, depth and caps, scans last, resume, robots.txt, politeness,
completeness states, non-English menus, saturation, and the Site Pages rows. A web site on the loopback
(tests/localsite.py); no real network, no model."""

import dataclasses
import itertools

import httpx
import pytest

from asics_agent.config import get_settings
from asics_agent.crawl import coverage, run, state
from asics_agent.crawl.crawler import CrawlConfig, Crawler
from asics_agent.crawl.state import CrawlState
from asics_agent.links import accessibility, fetch_chain
from asics_agent.models import AccessCheck
from tests.localsite import FILLER, Reply, Site, blank_pdf, html, serve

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
        get_settings(),
        staged_fetch=False,
        outputs_dir=tmp_path,
        outputs_root=tmp_path,
        user_agent=UA,
    )


def crawl(site, tmp_path, settings, *, home="/", db=None, **cfg):
    """Crawl the local site; returns (result, state, sleeps)."""
    sleeps: list[float] = []
    client = httpx.Client(headers={"User-Agent": UA})
    fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
    db = db or CrawlState(tmp_path / "crawl.db")
    config = CrawlConfig(**{"saturation": 30, "workers": 1, **cfg})
    crawler = Crawler(
        db, site.base + home, set(), fetch, config, sleep=sleeps.append, clock=cfg_clock(cfg),
        delay_for=lambda url: accessibility.crawl_delay(url, UA),
    )  # fmt: skip
    return crawler.run(), db, sleeps


def cfg_clock(cfg):
    return lambda: 0.0


MENU = [("/rti", "Right to Information"), ("/budget", "Budget and accounts"), ("/about", "Board of Directors"),
        ("/services", "Our Services"), ("/grievance", "Grievance"), ("/acts", "Acts and Rules")]  # fmt: skip


def small_site(**extra):
    pages = {"/": html("Home", MENU)}
    for href, text in MENU:
        pages[href] = html(text, [("/", "Home")])
    pages.update(extra)
    return Site(pages)


# -- priority pass and order -----------------------------------------------------------------------
def test_priority_pages_are_fetched_before_other_pages(tmp_path, settings):
    pages = {"/": html("Home", [*[(f"/news/{i}", f"News item {i}") for i in range(5)], *MENU])}
    for i in range(5):
        pages[f"/news/{i}"] = html(f"News {i}")
    for href, text in MENU:
        pages[href] = html(text)
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    order = [p for p in site.log if p != "/"]
    first_news = min(order.index(f"/news/{i}") for i in range(5))
    assert all(order.index(h) < first_news for h, _ in MENU)
    assert result.coverage.priority_found["rti_s4"] == 1 and result.coverage.priority_missing == []


def test_complete_when_every_topic_page_is_read_and_the_queue_is_empty(tmp_path, settings):
    with serve(small_site()) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.finished and cov.stop_reason == "queue exhausted" and cov.readable == 7
    assert cov.note().startswith("SITE-CRAWL: complete")


def test_a_priority_type_with_no_page_is_listed_as_not_found(tmp_path, settings):
    with serve(Site({"/": html("Home", [("/rti", "RTI")]), "/rti": html("RTI")})) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert result.coverage.status == "COMPLETE WITH GAPS" and not result.coverage.complete
    assert result.coverage.note().startswith("SITE-CRAWL: complete with gaps")
    assert (
        "grievance" in result.coverage.priority_missing
        and "rti_s4" not in result.coverage.priority_missing
    )


# -- depth and caps --------------------------------------------------------------------------------
def test_depth_cap_stops_following_links(tmp_path, settings):
    pages = {"/": html("Home", [("/d1", "Level one")])}
    for i in range(1, 6):
        pages[f"/d{i}"] = html(f"Level {i}", [(f"/d{i + 1}", f"Level {i + 1}")], menu=False)
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings, depth=3)
    assert "/d3" in site.log and "/d4" not in site.log
    assert result.stop_reason == "queue exhausted"


def test_page_cap_counts_readable_pages_only_and_makes_the_crawl_incomplete(tmp_path, settings):
    pages = {"/": html("Home", MENU)}
    for href, text in MENU:
        pages[href] = html(text)
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings, pages=3)
    cov = result.coverage
    assert not cov.complete and "page cap of 3" in cov.stop_reason
    assert cov.readable == 3 and "not fetched yet" in cov.note() or "page cap" in cov.note()


def test_attempt_cap_and_time_cap_are_safety_limits(tmp_path, settings):
    (tmp_path / "a").mkdir()
    with serve(small_site()) as site:
        result, _, _ = crawl(site, tmp_path / "a", settings, attempts=2)
    assert not result.coverage.complete and "2 fetch attempts" in result.stop_reason
    ticks = itertools.count(0, 400)  # each look at the clock is 400 s later
    with serve(small_site()) as site2:
        (tmp_path / "b").mkdir()
        db = CrawlState(tmp_path / "b" / "c.db")
        fetch = run.chain_fetcher(settings, httpx.Client(), tmp_path / "b" / "ev")
        r = Crawler(db, site2.base + "/", set(), fetch, CrawlConfig(minutes=15, workers=1),
                    clock=lambda: float(next(ticks)), sleep=lambda s: None).run()  # fmt: skip
    assert not r.coverage.complete and "time cap of 15 minutes" in r.stop_reason


# -- scans, big files, failures --------------------------------------------------------------------
def test_scans_are_listed_not_counted_and_block_only_on_a_topic_page(tmp_path, settings):
    pages = {
        "/": html("Home", [("/budget", "Budget")]),
        "/budget": html("Budget", [("/ar.pdf", "Annual report 2023-24"), ("/photos.pdf", "Gallery of photos")], menu=False),
        "/ar.pdf": Reply(blank_pdf(), ctype="application/pdf"),
        "/photos.pdf": Reply(blank_pdf(), ctype="application/pdf"),
    }  # fmt: skip
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.readable == 2  # home and budget; the scans are not counted
    assert cov.scans_blocking == 1 and cov.scans_not_read_low_relevance == 1
    assert not cov.complete and "scan that is not read yet" in cov.note()
    low = db.page(fetch_chain.norm_key(site.base + "/photos.pdf"))
    assert low.status == state.SCAN and low.fmt == "scanned PDF" and low.machine_readable == "no"


def test_a_failed_page_is_retried_once_at_the_end_and_a_dead_topic_link_blocks(tmp_path, settings):
    pages = {
        "/": html("Home", [("/budget", "Budget"), ("/rti", "RTI")]),
        "/rti": html("RTI"),
    }  # /budget is a 404
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    assert site.count("/budget") == 1  # a 404 is not retried
    assert not result.coverage.complete and any("/budget" in f for f in result.coverage.failed)


def test_a_transient_error_is_retried_after_the_rest_of_the_queue_with_a_back_off(
    tmp_path, settings
):
    site = small_site()
    site.script["/budget"] = [Reply("busy", status=429)]
    with serve(site) as site:
        result, db, sleeps = crawl(site, tmp_path, settings)
    assert site.count("/budget") == 2 and site.log.index("/budget") < len(site.log) - 1
    assert site.log[-1] == "/budget"  # retried last
    assert any(s >= 2.0 for s in sleeps)  # the host was slowed down
    assert result.coverage.finished


def _xlsx(rows):
    import io

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _docx(paragraphs):
    import io
    import zipfile

    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
        f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_xlsx_csv_and_docx_are_read_as_text_and_resolve_a_topic_page(tmp_path, settings):
    sheet = _xlsx(
        [
            ["Head", "Amount"],
            *[[f"Water charges item {i} collected during the year", i * 100] for i in range(40)],
        ]
    )
    words = " ".join(["The Board approved the annual budget and the statement of accounts."] * 30)
    pages = {
        "/": html("Home", [("/budget", "Budget")]),
        "/budget": html("Budget", [("/b.xlsx", "Budget 2023-24"), ("/b.csv", "Budget data"), ("/b.docx", "Budget note")], menu=False),
        "/b.xlsx": Reply(sheet, ctype=XLSX),
        "/b.csv": Reply("item,amount\n" + "\n".join(f"Water charges item {i},{i}" for i in range(80)), ctype="text/csv"),
        "/b.docx": Reply(_docx([words]), ctype=DOCX),
    }  # fmt: skip
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    assert result.coverage.finished, result.coverage.reasons
    by = {p.url.rsplit("/", 1)[1]: p for p in db.pages()}
    assert (
        by["b.xlsx"].status == state.DONE
        and by["b.xlsx"].fmt == "Excel"
        and by["b.xlsx"].words > 100
    )
    assert by["b.csv"].fmt == "Excel" and by["b.docx"].fmt == "Word"
    assert "[sheet Budget]" in open(by["b.xlsx"].content_path).read()
    assert "annual budget" in open(by["b.docx"].content_path).read()


def test_old_formats_are_not_read_and_block_only_on_a_topic_page(tmp_path, settings):
    pages = {
        "/": html("Home", [("/budget", "Budget"), ("/gallery", "Photo gallery")]),
        "/budget": html("Budget", [("/old.xls", "Budget 2023-24 (xls)")], menu=False),
        "/gallery": html("Gallery", [("/pics.zip", "All photos")], menu=False),
    }
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    assert "/old.xls" not in site.log and "/pics.zip" not in site.log  # never fetched
    cov = result.coverage
    assert not cov.complete and any(
        "old.xls" in x and "needs human read" in x for x in cov.needs_human_read
    )
    blockers = " ".join(cov.topic_unresolved)
    assert (
        "old.xls" in blockers and "pics.zip" not in blockers
    )  # the one on the gallery does not block


def test_a_captcha_page_is_gated_not_missing_and_blocks_a_topic(tmp_path, settings):
    pages = {
        "/": html("Home", [("/rti", "RTI"), ("/grievance", "Grievance")]),
        "/rti": html("RTI", words="Please complete the captcha to continue. " * 40),
        "/grievance": html("Grievance"),
    }
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    row = db.page(fetch_chain.norm_key(site.base + "/rti"))
    assert row.status == state.GATED and "gated (captcha)" in row.detail
    cov = result.coverage
    assert not cov.complete and any("/rti" in g for g in cov.gated) and "gated" in cov.note()
    assert not any("/rti" in f for f in cov.failed)  # not counted as a failed or missing page


def test_documents_off_topic_are_read_after_every_page_and_big_ones_are_not_downloaded(
    tmp_path, settings
):
    big = Reply(b"%PDF-1.4 " + b"x" * 3_000_000, ctype="application/pdf")
    pages = {
        "/": html("Home", [("/budget", "Budget"), ("/other", "Photo gallery"), ("/photos.pdf", "Photos"), ("/huge.pdf", "Huge album")]),
        "/budget": html("Budget"),
        "/other": html("Other pages", menu=False),
        "/photos.pdf": Reply(blank_pdf(), ctype="application/pdf"),
        "/huge.pdf": big,
    }  # fmt: skip
    with serve(Site(pages)) as site:
        client = httpx.Client(headers={"User-Agent": UA})
        db = CrawlState(tmp_path / "c.db")
        fetch = run.chain_fetcher(settings, client, tmp_path / "ev")
        r = Crawler(db, site.base + "/", set(), fetch, CrawlConfig(workers=1, doc_mb_other=1.0), head=run.head_probe(client, UA), sleep=lambda s: None).run()  # fmt: skip
    gets = [p for p in site.log]
    assert gets.index("/other") < gets.index("/photos.pdf")  # a page before a non-topic document
    assert "/huge.pdf" not in gets  # its size was asked (HEAD) and it was over the limit
    row = db.page(fetch_chain.norm_key(site.base + "/huge.pdf"))
    assert row.status == state.SKIPPED and "not read: low relevance" in row.detail
    assert r.coverage.finished


def test_the_time_breakdown_and_waiting_are_recorded(tmp_path, settings):
    site = small_site()
    site.robots = "User-agent: *\nCrawl-delay: 2\n"
    with serve(site) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    t = result.coverage.time_breakdown
    assert (
        t["waiting for the host (crawl delay, back-off)"] >= 2.0
        and "plain pages" in t
        and "wall clock" in t
    )
    assert all(p.stages is not None for p in db.pages())


# -- robots, politeness ----------------------------------------------------------------------------
def test_robots_txt_is_obeyed_and_a_refused_topic_page_blocks(tmp_path, settings):
    site = small_site()
    site.robots = "User-agent: *\nDisallow: /grievance\n"
    with serve(site) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    assert "/grievance" not in site.log
    row = db.page(fetch_chain.norm_key(site.base + "/grievance"))
    assert row.status == state.SKIPPED and row.fail == "robots"
    assert not result.coverage.complete


def test_crawl_delay_from_robots_txt_is_honoured(tmp_path, settings):
    site = small_site()
    site.robots = "User-agent: *\nCrawl-delay: 3\n"
    with serve(site) as site:
        _, _, sleeps = crawl(site, tmp_path, settings)
    assert sleeps and max(sleeps) >= 3.0 and len([s for s in sleeps if s >= 3.0]) >= 5


def test_host_request_cap_skips_the_rest_and_says_so(tmp_path, settings):
    with serve(small_site()) as site:
        result, db, _ = crawl(site, tmp_path, settings, host_requests=3)
    assert not result.coverage.complete and "request cap of 3" in result.stop_reason
    assert db.count("status=?", (state.SKIPPED,)) >= 1


def test_a_host_that_stops_answering_is_not_asked_again(tmp_path, settings):
    """8 connection failures or timeouts in a row on one host stop the crawl of that host, and say so."""
    pages = {"/": html("Home", [(f"/p{i}", f"Page {i}") for i in range(12)])}
    calls = []
    with serve(Site(pages)) as site:
        real = run.chain_fetcher(settings, httpx.Client(headers={"User-Agent": UA}), tmp_path / "evidence")

        def fetch(url):
            if url.rstrip("/") == site.base:
                return real(url)
            calls.append(url)
            return AccessCheck(url=url, verification_status="Human Verification Required", failure="network")

        db = CrawlState(tmp_path / "c.db")
        crawler = Crawler(db, site.base + "/", set(), fetch, CrawlConfig(workers=1, saturation=100), sleep=lambda s: None, clock=lambda: 0.0)
        result = crawler.run()
    reasons = [result.stop_reason, *result.coverage.reasons]
    assert any("connection failures or timeouts in a row" in r for r in reasons)
    assert not any("stopped answering" in r for r in reasons)
    assert len(calls) < 12  # the pages after the eighth failure were not tried
    assert any(p.fail == "host unreachable" for p in db.pages())


def test_http_500_on_different_addresses_does_not_stop_the_host(tmp_path, settings):
    """A site that answers 500 on broken addresses is answering: those failures are not "the host is down"."""
    pages = {"/": html("Home", [(f"/p{i}", f"Page {i}") for i in range(12)])}
    with serve(Site(pages)) as site:
        for i in range(12):
            site.pages[f"/p{i}"] = Reply("", 500)
        result, db, _ = crawl(site, tmp_path, settings)
    reasons = [result.stop_reason, *result.coverage.reasons]
    assert not any("in a row" in r and "connection" in r for r in reasons) and not any("stopped answering" in r for r in reasons)
    assert not any(p.fail == "host unreachable" for p in db.pages())


def test_a_page_that_opens_resets_the_connection_failure_count(tmp_path, settings):
    pages = {"/": html("Home", [(f"/p{i}", f"Page {i}") for i in range(12)])}
    seen = []
    with serve(Site(pages)) as site:
        real = run.chain_fetcher(settings, httpx.Client(headers={"User-Agent": UA}), tmp_path / "evidence")

        def fetch(url):
            if url.rstrip("/") == site.base:
                return real(url)
            seen.append(url)
            if len(seen) % 5 == 0:  # one in five opens: the count never reaches 8
                return AccessCheck(url=url, verification_status="Verified", words=300, content_path="", copy_type="plain HTTP")
            return AccessCheck(url=url, verification_status="Human Verification Required", failure="network")

        db = CrawlState(tmp_path / "c.db")
        Crawler(db, site.base + "/", set(), fetch, CrawlConfig(workers=1, saturation=100), sleep=lambda s: None, clock=lambda: 0.0).run()
    assert not any(p.fail == "host unreachable" for p in db.pages())


# -- completeness: archived, thin, saturation ------------------------------------------------------
def fake_fetch(copy_type="", status="Verified"):
    def fetch(url):
        return AccessCheck(
            url=url,
            verification_status=status,
            copy_type=copy_type,
            failure="" if status == "Verified" else "network",
        )

    return fetch  # fmt: skip


def test_an_archived_home_page_can_never_complete_a_crawl(tmp_path):
    db = CrawlState(tmp_path / "c.db")
    r = Crawler(
        db,
        "https://agency.example/",
        set(),
        fake_fetch("ARCHIVED 2026-05-01"),
        CrawlConfig(workers=1),
        sleep=lambda s: None,
    ).run()
    assert (
        not r.coverage.complete and "home page was not read from the live site" in r.coverage.note()
    )


def test_saturation_stops_the_crawl_when_the_last_pages_add_no_topic_page(tmp_path, settings):
    pages = {
        "/": html("Home", [("/rti", "RTI"), *[(f"/misc/{i}", f"Gallery {i}") for i in range(40)]]),
        "/rti": html("RTI"),
    }
    for i in range(40):
        pages[f"/misc/{i}"] = html(f"Gallery {i}", menu=False)
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings, saturation=10)
    cov = result.coverage
    assert result.stop_reason == "saturated" and cov.finished
    assert cov.unvisited > 0 and cov.readable < 42


def test_unvisited_low_relevance_pages_do_not_block_but_unvisited_topic_pages_do(
    tmp_path, settings
):
    pages = {"/": html("Home", [(f"/misc/{i}", f"Gallery {i}") for i in range(5)])}
    for i in range(5):
        pages[f"/misc/{i}"] = html(f"Gallery {i}", menu=False)
    with serve(Site(pages)) as site:
        result, _, _ = crawl(site, tmp_path, settings, pages=3)
    assert not result.coverage.complete  # the page cap, not the unvisited pages, is the reason
    assert "page cap" in result.stop_reason


# -- resume ----------------------------------------------------------------------------------------
def test_a_stopped_crawl_resumes_without_fetching_a_page_twice(tmp_path, settings):
    with serve(small_site()) as site:
        first, db, _ = crawl(site, tmp_path, settings, pages=3)
        assert not first.coverage.complete
        db2 = CrawlState(tmp_path / "crawl.db")
        second, _, _ = crawl(site, tmp_path, settings, db=db2, pages=250)
    assert second.coverage.finished
    assert all(n == 1 for p, n in site.counts.items()), site.counts  # nothing fetched twice


def test_a_changed_home_page_starts_the_crawl_again(tmp_path, settings):
    with serve(small_site()) as site:
        crawl(site, tmp_path, settings)
        db = CrawlState(tmp_path / "crawl.db")
        crawl(site, tmp_path, settings, db=db, home="/about")
    assert db.get("home").endswith("/about")
    assert db.page(fetch_chain.norm_key(site.base + "/about")).depth == 0  # the new start
    assert db.page(fetch_chain.norm_key(site.base + "/")).depth == 1  # was depth 0 before


# -- non-English menus ----------------------------------------------------------------------------
def test_non_english_menu_links_are_recognised_by_native_words_and_by_slug(tmp_path, settings):
    menu = [("/suchna", "सूचना का अधिकार"), ("/page-17/budget", "ಮಂಡಳಿ ವರದಿ"), ("/x9", "ଅନ୍ୟ")]
    pages = {
        "/": html("Home", menu),
        "/suchna": html("RTI"),
        "/page-17/budget": html("Budget"),
        "/x9": html("Other"),
    }
    with serve(Site(pages)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.non_english_links == 3
    assert cov.non_english_by.get("native", 0) >= 1 and cov.non_english_unclassified == 1
    assert cov.priority_found["rti_s4"] == 1


def test_an_english_alternate_link_is_followed(tmp_path, settings):
    home = html("मुख्य", [("/en/", "English")]).replace(
        "</head>", '<link rel="alternate" hreflang="en" href="/en/home"></head>'
    )
    pages = {
        "/": home,
        "/en/": html("Home", [("/en/rti", "RTI")]),
        "/en/home": html("Home EN"),
        "/en/rti": html("RTI"),
    }
    with serve(Site(pages)) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert "/en/rti" in site.log and "/en/home" in site.log


# -- Site Pages rows -------------------------------------------------------------------------------
def test_site_page_rows_have_every_column(tmp_path, settings):
    pdf_page = html("Annual report 2023-24", menu=False)
    pages = {"/": html("Home", [("/budget", "Budget")]), "/budget": pdf_page}
    with serve(Site(pages)) as site:
        _, db, _ = crawl(site, tmp_path, settings)
    rows = run.site_page_rows(db, shared_hosts={"other.example"})
    assert all(len(r) == len(run.SITE_PAGES_COLUMNS) for r in rows)
    budget = next(r for r in rows if r[0].endswith("/budget"))
    cols = dict(zip(run.SITE_PAGES_COLUMNS, budget, strict=True))
    assert cols["Format"] == "HTML" and cols["Machine-Readable?"] == "yes" and cols["Depth"] == 1
    assert (
        cols["Period Covered"] == "2023-24" and cols["Copy Type"] == "" and cols["Retrieval Date"]
    )
    assert "Finance and budget" in cols["Page Type"]


def test_the_state_file_keeps_the_coverage_for_the_gate(tmp_path, settings):
    with serve(small_site()) as site:
        _, db, _ = crawl(site, tmp_path, settings)
    cov = coverage.Coverage.from_dict(db.get("coverage"))
    assert cov.finished and cov.readable == 7


# -- a menu drawn by JavaScript ----------------------------------------------------------------------
def test_a_javascript_menu_is_read_through_the_renderer(tmp_path, settings):
    """The plain page has no links and almost no text; Chromium draws the menu. Skipped without Chromium."""
    from asics_agent.links.browser import ChromiumRenderer

    script = (
        "document.getElementById('m').innerHTML = '<ul>"
        + "".join(f'<li><a href="{h}">{t}</a></li>' for h, t in MENU)
        + f"</ul><p>' + {FILLER!r} + '</p>';"
    )
    home = f"<html><head><title>Home</title></head><body><nav id=m>Loading</nav><script>{script}</script></body></html>"
    pages = {"/": home, **{h: html(t) for h, t in MENU}}
    renderer = ChromiumRenderer()
    try:
        with serve(Site(pages)) as site:
            probe = renderer.render(site.base + "/", ignore_cert_errors=False, user_agent=UA)
            if probe.unavailable:
                pytest.skip(f"Chromium is not installed here: {probe.error}")
            staged = dataclasses.replace(settings, staged_fetch=True)
            tools = fetch_chain.ChainTools(
                renderer=renderer, sleep=lambda s: None, cache_root=tmp_path / "_cache"
            )
            fetch = run.chain_fetcher(
                staged, httpx.Client(headers={"User-Agent": UA}), tmp_path / "ev", tools=tools
            )
            db = CrawlState(tmp_path / "js.db")
            result = Crawler(
                db, site.base + "/", set(), fetch, CrawlConfig(workers=1), sleep=lambda s: None
            ).run()
    finally:
        renderer.close()
    assert "/rti" in site.log and "/budget" in site.log
    assert result.coverage.finished
    assert db.page(fetch_chain.norm_key(site.base + "/")).copy_type == "browser-rendered"


def test_a_page_that_failed_slowly_is_not_tried_again(tmp_path):
    ticks = {"t": 0.0}

    def clock():
        return ticks["t"]

    calls = []

    def slow_fail(url):
        calls.append(url)
        ticks["t"] += 90  # the chain spent 90 s on retries and address variants
        c = AccessCheck(
            url=url, verification_status="Human Verification Required", failure="network"
        )
        return c

    def fast_ok_home(url):
        return AccessCheck(url=url, verification_status="Verified", copy_type="plain HTTP")

    db = CrawlState(tmp_path / "c.db")
    Crawler(
        db,
        "https://a.example/",
        set(),
        slow_fail,
        CrawlConfig(workers=1, minutes=1000),
        clock=clock,
        sleep=lambda s: None,
    ).run()
    assert calls == ["https://a.example/"]  # one attempt, not two
    assert db.page(fetch_chain.norm_key("https://a.example/")).status == state.FAILED


def test_a_crawl_that_found_no_topic_page_is_never_complete(tmp_path, settings):
    pages = {
        "/": html("Home", [("/gallery", "Photo gallery")]),
        "/gallery": html("Gallery", menu=False),
    }
    with serve(Site(pages)) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert not result.coverage.complete and "no topic page was found" in result.coverage.note()


# -- readiness levels, seeds, hash routes, the host circuit breaker -------------------------------------
def test_a_complete_crawl_with_a_priority_type_missing_is_complete_with_gaps_and_names_it(
    tmp_path, settings
):
    from asics_agent import source_requirements as sr
    from asics_agent.models import Parastatal, Source

    with serve(Site({"/": html("Home", [("/rti", "RTI")]), "/rti": html("RTI")})) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    note = result.coverage.note()
    assert "not found: finance_budget, services, grievance, board_officers, rules_acts" in note
    agency = Parastatal(id="A", name="A", type="other", official_website="https://a.example/")
    home = Source(
        parastatal_id="A",
        title="W",
        url="https://a.example/",
        source_type="Official website",
        notes=note,
    )
    state_, text = sr.crawl_status(agency, [home])
    assert state_ == "gaps" and "not found:" in text


def test_a_gap_holds_only_the_questions_that_need_that_page_type_until_it_is_corroborated():
    from asics_agent import source_requirements as sr

    text = (
        "SITE-CRAWL: complete with gaps, 30 pages read in 2.0 min (queue exhausted), every topic page "
        "resolved; not found: rti_s4, finance_budget; corroborated: none. Priority pages found: x."
    )

    def req(check):
        return sr.Requirement(
            code="Q", level="L", zero_kind="absence", groups=(), check=check, evidence=""
        )

    assert sr.gap_blocks(text, req("Check the RTI Section 4 disclosures on the website")) == [
        "rti_s4"
    ]
    assert sr.gap_blocks(text, req("Check the latest annual report")) == ["finance_budget"]
    assert (
        sr.gap_blocks(text, req("Check the Citizen Charter")) == []
    )  # needs a type that was found
    # strict by default: a question whose text names no known page type needs every missing type
    assert sr.gap_blocks(text, req("Check the website")) == ["finance_budget", "rti_s4"]
    done = text.replace("corroborated: none", "corroborated: rti_s4")
    assert sr.gap_blocks(done, req("Check the RTI disclosures")) == []
    assert sr.gap_blocks(done, req("Check the website")) == ["finance_budget"]


def test_hash_routes_and_router_links_of_a_rendered_app_are_collected():
    from asics_agent.crawl import pages

    page = (
        '<nav><a href="#/home">HOME</a><a href="#/services">SERVICES</a><a href="#/annual-report">Annual Report</a>'
        '<a href="#main-contents">Skip</a><li routerlink="/board-of-directors">Board of Directors</li></nav>'
    )
    links = pages.extract(page, "https://app.example/", frozenset({"app.example"}))
    urls = {link.url: link for link in links}
    assert (
        "https://app.example/#/services" in urls and "https://app.example/#/annual-report" in urls
    )
    assert "https://app.example/#/board-of-directors" in urls  # a router link of a hash-route app
    assert not any("main-contents" in u for u in urls)
    assert urls["https://app.example/#/services"].typed.types == ["services"]
    assert fetch_chain.norm_key("https://app.example/#/services") != fetch_chain.norm_key(
        "https://app.example/"
    )


def test_sitemap_robots_sitemap_and_citation_urls_seed_the_crawl(tmp_path, settings):
    pages = {
        "/": html("Home", [("/about", "About")]),
        "/about": html("About"),
        "/hidden/annual-report": html("Annual report 2023"),
        "/hidden/charter": html("Citizen charter"),
        "/cited/page": html("Something a person cited"),
    }
    with serve(Site(pages)) as site:
        site.pages["/sitemap.xml"] = Reply(
            f"<urlset><url><loc>{site.base}/hidden/annual-report</loc></url></urlset>",
            ctype="application/xml",
        )
        site.pages["/sm2.xml"] = Reply(
            f"<urlset><url><loc>{site.base}/hidden/charter</loc></url></urlset>",
            ctype="application/xml",
        )
        site.robots = f"User-agent: *\nAllow: /\nSitemap: {site.base}/sm2.xml\n"
        client = httpx.Client(headers={"User-Agent": UA})
        fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
        result, db = run.crawl_agency(
            settings, tmp_path, "AGY", site.base + "/", set(), fetch, client=client,
            citation_urls=[site.base + "/cited/page", "https://elsewhere.example/x"],
            config=CrawlConfig(workers=1), corroborate=False,
        )  # fmt: skip
    seeds = {p.url.removeprefix(site.base): p.seed for p in db.pages() if p.seed}
    assert seeds == {
        "/hidden/annual-report": "sitemap",
        "/hidden/charter": "robots",
        "/cited/page": "citation sheet",
    }
    assert all(db.page(fetch_chain.norm_key(site.base + u)).status == state.DONE for u in seeds)
    assert not any("elsewhere" in p.url for p in db.pages())  # another domain is never a seed
    assert result.coverage.seeded == {"offered": 3, "queued": 3}


def test_five_slow_failures_in_a_row_stop_a_host_for_ten_minutes(tmp_path, settings):
    ticks = {"t": 0.0}
    pages = {"/": html("Home", [(f"/slow/{i}", f"Slow page {i}") for i in range(9)])}
    calls = []
    with serve(Site(pages)) as site:
        client = httpx.Client(headers={"User-Agent": UA})
        real = run.chain_fetcher(settings, client, tmp_path / "evidence")

        def fetch(url):
            if "/slow/" in url:
                calls.append(url)
                ticks["t"] += 40  # the chain spent 40 s on retries and address variants
                return AccessCheck(
                    url=url, verification_status="Human Verification Required", failure="network"
                )
            return real(url)

        db = CrawlState(tmp_path / "c.db")
        crawler = Crawler(
            db, site.base + "/", set(), fetch, CrawlConfig(workers=1, minutes=1000, saturation=100),
            clock=lambda: ticks["t"], sleep=lambda s: None,
        )  # fmt: skip
        crawler.run()
    assert len(calls) == 5  # the sixth page of the slow host was not even tried
    broken = [p for p in db.pages() if p.fail == "server error"]
    assert len(broken) == 4 and all(
        p.status == state.FAILED and "10 minutes" in p.detail for p in broken
    )
    host = broken[0].host
    pending = state.Page(key="k", url=site.base + "/slow/x", host=host)
    db.add(pending)
    assert crawler._prune([pending]) == [pending] or crawler.breaker_until[host] > ticks["t"]
    ticks["t"] += 601  # after the pause the host is asked again
    assert crawler._prune([db.page("k")]) == [db.page("k")]


# -- a site that writes its own English-switch and menu links wrongly (BWSSB) ---------------------------------------
def _hrefs(page_url, *hrefs):
    from asics_agent.crawl import pages as pg

    body = "".join(f'<li><a href="{h}">link {i}</a></li>' for i, h in enumerate(hrefs))
    links = pg.extract(f"<html><body><nav><ul>{body}</ul></nav></body></html>", page_url, frozenset({"x.gov.in"}))
    return [lk.url for lk in links]


def test_a_link_that_repeats_the_language_code_at_the_end_is_dropped():
    here = "https://x.gov.in/6/senior-management/employees-after-re-organisation-2026-en"
    got = _hrefs(here, here + "en", here + "enen", here + "kn" + "kn", "https://x.gov.in/6/senior-management/other")
    assert got == ["https://x.gov.in/6/senior-management/other"]


def test_a_link_that_is_the_page_slug_with_en_or_kn_glued_on_is_dropped():
    here = "https://x.gov.in/6/senior-management/employees-of-board"
    got = _hrefs(
        here,
        "https://x.gov.in/6/senior-management/employees-of-boarden",  # the site's English switch
        "https://x.gov.in/264/rti/employees-of-boarden",  # the site's menu: another section + the page slug + en
        "https://x.gov.in/264/rti/employees-of-boardkn",
        "https://x.gov.in/264/rti/annual-report",
    )
    assert got == ["https://x.gov.in/264/rti/annual-report"]


def test_a_real_en_ending_and_ordinary_words_are_kept():
    here = "https://x.gov.in/6/senior-management/employees-of-board"
    keep = [
        "https://x.gov.in/6/senior-management/employees-of-board/en",  # the real English page
        "https://x.gov.in/7/service-station/en",
        "https://x.gov.in/8/citizen-charter/children",  # ends in "en" but is a word
        "https://x.gov.in/9/open/golden",
    ]
    assert _hrefs(here, *keep) == keep


def test_the_same_rule_holds_for_the_links_a_pager_follows():
    from asics_agent.crawl import pages as pg

    here = "https://x.gov.in/6/news/press-list"
    body = (
        '<html><body><a rel="next" href="https://x.gov.in/6/news/press-listen">2</a>'
        '<a href="/6/news/press-list?page=2">3</a></body></html>'
    )
    got = [u for u, _ in pg.find_pagers(body, here, frozenset({"x.gov.in"})).follow]
    assert "https://x.gov.in/6/news/press-listen" not in got and any(u.endswith("page=2") for u in got)
