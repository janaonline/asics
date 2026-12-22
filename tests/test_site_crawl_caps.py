"""Build 4: the decision crawl's two caps (HTML parent pages, documents) and its limits. A web site on the loopback
(tests/localsite.py); no real network, no model. With the setting off nothing here applies (the first tests say so)."""

import dataclasses

import httpx
import pytest

from asics_agent.config import get_settings
from asics_agent.crawl import run, state
from asics_agent.crawl.crawler import OFF, CrawlConfig, Crawler
from asics_agent.crawl.state import CrawlState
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


def crawl(site, tmp_path, settings, **cfg):
    client = httpx.Client(headers={"User-Agent": UA})
    fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
    db = CrawlState(tmp_path / "crawl.db")
    config = CrawlConfig(**{"saturation": 30, "workers": 1, **cfg})
    crawler = Crawler(db, site.base + "/", set(), fetch, config, sleep=lambda s: None, clock=lambda: 0.0)
    return crawler.run(), db


def csv(n):
    return Reply("item,amount\n" + "\n".join(f"Water charges item {n} {i},{i}" for i in range(80)), ctype="text/csv")


def site_with(n_pages: int, n_docs: int) -> Site:
    links = [(f"/p{i}", f"Page number {i}") for i in range(n_pages)] + [(f"/d{i}.csv", f"Data file {i}") for i in range(n_docs)]
    pages = {"/": html("Home", links)}
    for i in range(n_pages):
        pages[f"/p{i}"] = html(f"Page {i}", menu=False)
    for i in range(n_docs):
        pages[f"/d{i}.csv"] = csv(i)
    return Site(pages)


def done(db, kind):
    return db.count("status=? AND kind=?", (state.DONE, kind))


# -- the setting off: the old behaviour -------------------------------------------------------------------------
def old_config(settings) -> CrawlConfig:
    """The config exactly as it was built before build 4: only the old settings, no decision caps."""
    return CrawlConfig(
        pages=settings.site_crawl_pages, minutes=settings.site_crawl_minutes, attempts=settings.site_crawl_attempts,
        depth=settings.site_crawl_depth, priority_pages=settings.site_crawl_priority_pages,
        saturation=settings.site_crawl_saturation, host_requests=settings.site_crawl_host_requests,
        lenient=settings.crawl_incomplete_on_dead_link == "lenient",
        pager_per_list=settings.site_crawl_pager_per_list, pager_per_agency=settings.site_crawl_pager_per_agency,
    )  # fmt: skip


def test_with_the_setting_off_the_crawl_config_is_the_old_one(settings):
    assert settings.site_decisions is False
    cfg = CrawlConfig.from_settings(settings)
    assert cfg == old_config(settings)
    assert (cfg.parent_pages, cfg.doc_pages) == (0, 0)  # the caps are not read
    assert (cfg.doc_extra_depth, cfg.doc_mb_other, cfg.workers) == (1, 10.0, 2)  # the fields the tool changes keep their old values
    assert run.crawl_limits(settings) == (settings.site_crawl_pages, settings.site_crawl_minutes)


def test_the_parent_and_document_settings_alone_change_nothing_while_the_tool_is_off(settings):
    s = dataclasses.replace(settings, site_crawl_parent_pages=3, site_crawl_doc_pages=1)
    assert CrawlConfig.from_settings(s) == CrawlConfig.from_settings(settings) == old_config(settings)
    assert run.crawl_limits(s) == (settings.site_crawl_pages, settings.site_crawl_minutes)


def test_with_the_setting_off_one_combined_page_cap_still_stops_the_crawl(tmp_path, settings):
    with serve(site_with(8, 3)) as site:
        result, db = crawl(site, tmp_path, settings, pages=4)
    assert "page cap of 4" in result.stop_reason and "parent cap" not in result.stop_reason
    assert db.count("status=?", (state.DONE,)) == 4  # pages and documents share the one cap


# -- the setting on ---------------------------------------------------------------------------------------------
def test_with_the_setting_on_the_limits_are_lifted_and_the_two_caps_are_read(settings):
    s = dataclasses.replace(settings, site_decisions=True)
    cfg = CrawlConfig.from_settings(s)
    assert (cfg.parent_pages, cfg.doc_pages, cfg.pages) == (800, 100, 900)
    assert cfg.minutes == 120.0 and cfg.attempts == OFF and cfg.saturation == OFF and cfg.priority_pages == 0
    assert (cfg.depth, cfg.host_requests, cfg.doc_extra_depth, cfg.doc_mb_other) == (8, 20_000, 2, 60.0)
    assert (cfg.pager_per_list, cfg.pager_per_agency) == (50, 500)
    assert run.crawl_limits(s) == (900, 120.0)


def test_the_caps_are_settings(settings):
    s = dataclasses.replace(settings, site_decisions=True, site_crawl_parent_pages=12, site_crawl_doc_pages=7,
                            site_decisions_crawl_minutes=45.0)  # fmt: skip
    cfg = CrawlConfig.from_settings(s)
    assert (cfg.parent_pages, cfg.doc_pages, cfg.minutes) == (12, 7, 45.0)
    assert run.crawl_limits(s) == (19, 45.0)


def test_parent_cap_stops_html_pages_and_says_so(tmp_path, settings):
    with serve(site_with(12, 0)) as site:
        result, db = crawl(site, tmp_path, settings, parent_pages=5, doc_pages=100, pages=105)
    assert done(db, "page") == 5
    assert "parent cap of 5 HTML pages" in result.stop_reason
    cov = result.coverage
    assert not cov.complete and "parent cap" in cov.note()


def test_document_cap_stops_documents_but_html_pages_go_on(tmp_path, settings):
    with serve(site_with(4, 6)) as site:
        result, db = crawl(site, tmp_path, settings, parent_pages=50, doc_pages=2, pages=52)
    assert done(db, "doc") == 2 and done(db, "page") == 5  # home + 4 pages, every one read
    assert "document cap of 2 documents" in result.stop_reason and "parent cap" not in result.stop_reason
    assert "document cap" in result.coverage.note()


def test_documents_are_still_read_after_the_parent_cap_is_full(tmp_path, settings):
    with serve(site_with(8, 3)) as site:
        result, db = crawl(site, tmp_path, settings, parent_pages=3, doc_pages=100, pages=103)
    assert done(db, "page") == 3 and done(db, "doc") == 3  # all three documents, after the parents stopped
    assert "parent cap of 3" in result.stop_reason and "document cap" not in result.stop_reason


def test_both_caps_full_names_both_reasons(tmp_path, settings):
    with serve(site_with(8, 6)) as site:
        result, db = crawl(site, tmp_path, settings, parent_pages=3, doc_pages=2, pages=5)
    assert done(db, "page") == 3 and done(db, "doc") == 2
    assert "parent cap of 3" in result.stop_reason and "document cap of 2" in result.stop_reason


def test_a_crawl_under_both_caps_ends_normally(tmp_path, settings):
    with serve(site_with(3, 2)) as site:
        result, db = crawl(site, tmp_path, settings, parent_pages=50, doc_pages=50, pages=100)
    assert result.stop_reason == "queue exhausted" and done(db, "page") == 4 and done(db, "doc") == 2


def test_a_rerun_with_the_same_caps_fetches_nothing_new(tmp_path, settings):
    with serve(site_with(8, 3)) as site:
        crawl(site, tmp_path, settings, parent_pages=3, doc_pages=100, pages=103)
        first = len(site.log)
        result, db = crawl(site, tmp_path, settings, parent_pages=3, doc_pages=100, pages=103)
    assert len(site.log) == first and "parent cap of 3" in result.stop_reason
