"""Pagination in the deep site crawl: the plain pager links are followed (rel=next, ?page=N, numbered links), with
caps, at the list's own depth; a Load More that is seen and not clicked, a pager cut by a cap, and a pager with
no link are marked open and make a topic crawl INCOMPLETE; a carousel, a phone number and a table paged on
screen are not pagers. A web site on the loopback (tests/localsite.py); no Chromium, no network, no model."""

import sqlite3

import pytest

from asics_agent.crawl import coverage, run, state
from asics_agent.crawl import pages as pages_mod
from asics_agent.crawl.state import CrawlState
from tests.localsite import Site, html, serve
from tests.test_site_crawl import MENU, clean_state, crawl, settings, small_site  # noqa: F401

PAGER_CSS = '<ul class="pagination">{}</ul>'


def list_page(n: int, last: int, *, numbered: bool = True, rel_next: bool = True, back: str = "") -> str:
    """Page n of 1..last of the RTI list: a document page per list page, a numbered bar and a Next link."""
    docs = [(f"/rti/doc-{n}", f"RTI disclosure {n}")]
    bar = ""
    if numbered:
        bar += "".join(f'<li><a href="/rti?page={i}">{i}</a></li>' for i in range(1, min(last, n + 2) + 1) if i != n)
    if n < last and rel_next:
        bar += f'<li><a rel="next" href="/rti?page={n + 1}">Next</a></li>'
    if back:
        bar += f'<li><a href="{back}">Back to the start</a></li>'
    body = html("Right to Information", docs + [("/", "Home")], menu=False)
    return body.replace("</body>", PAGER_CSS.format(bar) + "</body>")


def paged_site(last: int, **kw) -> Site:
    site = small_site()
    site.pages["/rti"] = type(site.pages["/rti"])(list_page(1, last, **kw))
    for n in range(2, last + 1):
        site.pages[f"/rti?page={n}"] = type(site.pages["/rti"])(list_page(n, last, **kw))
    for n in range(1, last + 1):
        site.pages[f"/rti/doc-{n}"] = type(site.pages["/rti"])(html(f"RTI disclosure {n}"))
    return site


# -- 1. numbered pagination -------------------------------------------------------------------------------
def test_numbered_pages_are_all_followed_and_the_crawl_stays_complete(tmp_path, settings):
    with serve(paged_site(5)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    for n in range(2, 6):
        assert f"/rti?page={n}" in site.log
    assert all(f"/rti/doc-{n}" in site.log for n in range(1, 6))  # documents of every list page
    cov = result.coverage
    assert cov.finished and not cov.pager_open
    assert cov.pagers["followed"] == 4 and cov.pagers["open"] == 0
    assert cov.note().startswith("SITE-CRAWL: complete")
    # the pager pages sit at the list's own depth, not one deeper each
    depths = {p.url.rsplit("/", 1)[-1]: p.depth for p in db.pages() if p.pager_root}
    assert set(depths.values()) == {1}


# -- 2. the cap: a chain longer than the cap is incomplete --------------------------------------------------
def test_a_pager_chain_longer_than_the_cap_says_incomplete(tmp_path, settings):
    with serve(paged_site(30, numbered=False)) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.status == coverage.INCOMPLETE
    assert cov.pagers["followed"] == 10  # the default cap per list
    assert cov.pagers["blocking"] == 1 and "/rti?page=11" in cov.pager_open[0]
    assert "beyond the pager cap" in cov.pager_open[0]
    note = cov.note()
    assert note.startswith("SITE-CRAWL: incomplete") and "not fully followed" in note
    assert len([u for u in site.log if u.startswith("/rti?page=")]) == 10


def test_the_agency_cap_stops_pager_pages_across_lists(tmp_path, settings):
    with serve(paged_site(30, numbered=False)) as site:
        result, _, _ = crawl(site, tmp_path, settings, pager_per_list=20, pager_per_agency=4)
    assert result.coverage.pagers["followed"] == 4 and not result.coverage.complete


# -- 3. a loop ends without fetching a page twice -----------------------------------------------------------
def test_a_pager_that_loops_back_ends_without_a_second_fetch(tmp_path, settings):
    site = paged_site(3, numbered=False)
    site.pages["/rti?page=3"] = type(site.pages["/rti"])(list_page(3, 3, back="/rti"))
    with serve(site) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert site.count("/rti?page=2") == 1 and site.count("/rti?page=3") == 1 and site.count("/rti") == 1
    assert result.coverage.finished and result.coverage.pagers["followed"] == 2


def test_a_page_that_adds_no_new_link_ends_the_chain(tmp_path, settings):
    site = paged_site(8, numbered=False)
    site.pages["/rti?page=3"] = type(site.pages["/rti"])(
        html("Right to Information", [("/rti/doc-1", "RTI disclosure 1")], menu=False).replace(
            "</body>", PAGER_CSS.format('<li><a rel="next" href="/rti?page=4">Next</a></li>') + "</body>"
        )
    )  # page 3 shows only documents already known
    with serve(site) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert "/rti?page=4" not in site.log and result.coverage.finished


# -- 6. what is not a pager ---------------------------------------------------------------------------------
NOT_PAGERS = (
    '<div id="myCarousel"><a class="carousel-control-prev" href="#myCarousel">Previous</a>'
    '<a class="carousel-control-next" href="#myCarousel">Next</a></div>'
    '<a href="tel:1916">1916</a><a href="/14420">14420</a>'
    '<a href="/news-list/3">View more</a><a href="/gallery">View all</a><button>Read more</button>'
)


def test_a_carousel_a_phone_number_and_plain_view_more_links_are_not_pagers():
    found = pages_mod.find_pagers(f"<html><body>{NOT_PAGERS}</body></html>", "http://x.test/", frozenset({"x.test"}))
    assert found.kinds == [] and not found.follow and not found.open


def test_a_site_with_only_those_is_complete_with_no_pager(tmp_path, settings):
    site = small_site()
    site.pages["/"] = type(site.pages["/rti"])(
        html("Home", MENU).replace("</body>", NOT_PAGERS + "</body>")
    )
    site.pages["/gallery"] = type(site.pages["/rti"])(html("Gallery"))
    site.pages["/news-list/3"] = type(site.pages["/rti"])(html("News"))
    with serve(site) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    assert result.coverage.finished and result.coverage.pagers["lists"] == 0
    assert not any("page=" in u for u in site.log)


# -- 7. a table paged on screen -----------------------------------------------------------------------------
DATATABLE = (
    '<div class="dataTables_wrapper"><table><tr><td>row</td></tr></table>'
    '<div class="dataTables_paginate paging_simple_numbers">'
    '<a class="paginate_button previous disabled" href="#">Previous</a>'
    '<span><a class="paginate_button current" href="#">1</a><a class="paginate_button" href="#">2</a></span>'
    '<a class="paginate_button next" href="#">Next</a></div></div>'
)


def test_a_table_paged_on_screen_is_not_open_and_nothing_is_clicked(tmp_path, settings):
    site = small_site()
    site.pages["/rti"] = type(site.pages["/rti"])(html("Right to Information").replace("</body>", DATATABLE + "</body>"))
    with serve(site) as site:
        before = set()
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.finished and not cov.pager_open and cov.pagers["open"] == 0
    assert cov.pagers["client_side"] == 1 and cov.pagers["followed"] == 0
    page = db.page(pages_mod.norm_key(site.base + "/rti"))
    assert page.pager == "client-side" and page.pager_open == 0
    assert set(site.log) <= {"/", "/rti", "/budget", "/about", "/services", "/grievance", "/acts"} | before
    rows = run.site_page_rows(db)
    cells = [r[-1] for r in rows if r[0].endswith("/rti")]
    assert cells and "paged on screen" in cells[0]


# -- a Load More that is seen and not clicked -----------------------------------------------------------------
LOAD_MORE = '<button class="btn load-more">Load more</button>'


def test_a_load_more_on_a_topic_page_is_open_and_the_note_says_incomplete(tmp_path, settings):
    site = small_site()
    site.pages["/rti"] = type(site.pages["/rti"])(html("Right to Information").replace("</body>", LOAD_MORE + "</body>"))
    with serve(site) as site:
        result, db, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.status == coverage.INCOMPLETE and cov.pagers["blocking"] == 1
    assert "Load More that was seen but not clicked" in cov.pager_open[0]
    assert cov.note().startswith("SITE-CRAWL: incomplete") and "/rti" in cov.note()
    cell = [r[-1] for r in run.site_page_rows(db) if r[0].endswith("/rti")][0]
    assert "OPEN" in cell and "load-more" in cell


def test_a_load_more_on_a_gallery_is_listed_but_does_not_block(tmp_path, settings):
    site = small_site()
    site.pages["/"] = type(site.pages["/rti"])(html("Home", [*MENU, ("/gallery", "Photo gallery")]))
    site.pages["/gallery"] = type(site.pages["/rti"])(html("Photo gallery").replace("</body>", LOAD_MORE + "</body>"))
    with serve(site) as site:
        result, _, _ = crawl(site, tmp_path, settings)
    cov = result.coverage
    assert cov.finished and not cov.pager_open
    assert cov.pager_listed and "/gallery" in cov.pager_listed[0] and cov.pagers["open"] == 1


def test_a_pager_with_no_link_in_it_is_open():
    page = '<html><body><ul class="pagination"><li><a href="#">Next</a></li><li><a href="#">2</a></li></ul></body></html>'
    found = pages_mod.find_pagers(page, "http://x.test/", frozenset({"x.test"}))
    assert found.open and "next" in found.kinds and not found.follow


def test_page_parameters_are_not_skipped_by_the_rules():
    rules = pages_mod.load_rules()
    assert not ({"page", "pageno", "paged", "pageindex", "pg"} & rules.skip_params)
    found = pages_mod.find_pagers(
        '<a href="/l?PageIndex=2">2</a><a href="/l/page/3">3</a>', "http://x.test/l", frozenset({"x.test"})
    )
    assert [u for u, _ in found.follow] == ["http://x.test/l?PageIndex=2", "http://x.test/l/page/3"]


def test_a_state_file_from_before_pagination_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    new = ("pager", "pager_root", "pager_open", "pager_cut")
    ddl = state.SCHEMA.replace(
        "promotion TEXT DEFAULT '',\n  pager TEXT DEFAULT '', pager_root TEXT DEFAULT '', "
        "pager_open INTEGER DEFAULT 0, pager_cut INTEGER DEFAULT 0",
        "promotion TEXT DEFAULT ''",
    )
    assert not any(c in ddl for c in new)  # the schema of the version before
    old.executescript(ddl)
    old.execute("INSERT INTO pages(key, url, depth) VALUES('k', 'http://x.test/', 0)")
    old.commit()
    old.close()
    db = CrawlState(path)
    page = db.page("k")
    assert page.pager == "" and page.pager_root == "" and page.pager_open == 0 and page.pager_cut == 0
