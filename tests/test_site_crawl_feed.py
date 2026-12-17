"""Stage 2c: the site crawl (crawl/) feeds the Citation Sheet after the menu pass. Free: a local web site, practice
services and the scripted Claude; no network, no model, no real workbook."""

import dataclasses
import re
import sqlite3
from pathlib import Path

import httpx
import pytest

from asics_agent import costs, practice
from asics_agent import source_requirements as sr
from asics_agent.agents import links_builder
from asics_agent.agents.common import dedupe_sources
from asics_agent.config import get_settings
from asics_agent.crawl import coverage, pages, promote, run, state
from asics_agent.crawl.crawler import CrawlConfig
from asics_agent.crawl.seeds import Seed
from asics_agent.crawl.state import CrawlState, Page
from asics_agent.links import accessibility, fetch_chain, scan_reading
from asics_agent.models import Source
from asics_agent.run_options import RunOptions
from tests.localsite import Site, blank_pdf, html, serve, Reply

UA = "test-agent ASICS-link-check/1.0"
RULES = pages.load_rules()
TOPIC = set(RULES.topic_codes)


@pytest.fixture(autouse=True)
def clean_state():
    accessibility._robots_cache.clear()
    fetch_chain._slots.clear()
    fetch_chain.CLOCK.begin()
    scan_reading.reset_run() if hasattr(scan_reading, "reset_run") else None
    yield


def page(key, *, raw=0.0, target="", depth=2, types="", status=state.DONE, fmt="HTML", copy="plain HTTP", **kw):
    url = kw.pop("url", f"https://x.gov.in/{key}")
    return Page(
        key=key, url=url, host="x.gov.in", depth=depth, status=status, fmt=fmt,
        decision_raw=raw, decision_score=raw, decision_target=target, page_types=types, link_types=types,
        copy_type=copy, seq=kw.pop("seq", len(key)), title=key, **kw,
    )  # fmt: skip


def db_with(*pages_):
    db = CrawlState(":memory:")
    for p in pages_:
        db.add(p)
    return db


def go(db, rows=(), per_target=5, per_agency=40):
    return promote.promote(
        db, list(rows), own_ok=lambda u: "x.gov.in" in u, threshold=3.0, topic_codes=TOPIC,
        per_target=per_target, per_agency=per_agency,
    )  # fmt: skip


# -- 2. the hook's decision is stored with each page --------------------------------------------------------
def test_an_old_state_file_gets_the_decision_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    old = state.SCHEMA.replace(
        ",\n  decision_score REAL DEFAULT 0, decision_raw REAL DEFAULT 0, decision_target TEXT DEFAULT '',\n"
        "  decision_reason TEXT DEFAULT '', promoted_rank INTEGER DEFAULT 0, promotion TEXT DEFAULT ''",
        "",
    )  # the file an earlier version wrote
    assert "decision_raw" not in old
    con.executescript(old)
    con.commit()
    con.close()
    db = CrawlState(path)
    columns = {r[1] for r in db._db.execute("PRAGMA table_info(pages)")}
    assert {"decision_score", "decision_raw", "decision_target", "decision_reason", "promoted_rank", "promotion"} <= columns


def test_the_crawler_stores_score_raw_score_and_target_when_a_link_is_queued(tmp_path):
    from tests.test_site_crawl import crawl as crawl_local
    from tests.test_site_crawl import settings as _  # noqa: F401

    from asics_agent.crawl import decide

    site_pages = {"/": html("Home", [(f"/rti/{i}", f"RTI part {i}") for i in range(12)] + [("/budget", "Budget")])}
    for i in range(12):
        site_pages[f"/rti/{i}"] = html(f"RTI {i}")
    site_pages["/budget"] = html("Budget")
    st = dataclasses.replace(get_settings(), staged_fetch=False, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA)
    sleeps = []
    with serve(Site(site_pages)) as site:
        from asics_agent.crawl.crawler import Crawler

        db = CrawlState(tmp_path / "c.db")
        client = httpx.Client(headers={"User-Agent": UA})
        fetch = run.chain_fetcher(st, client, tmp_path / "evidence")
        Crawler(db, site.base + "/", set(), fetch, CrawlConfig(saturation=30, workers=1), sleep=sleeps.append,
                decider=decide.load_decider(), clock=lambda: 0.0).run()
    rti = [p for p in db.pages() if "/rti/" in p.url]
    assert len(rti) == 12 and all(p.decision_target == "rti_disclosure" for p in rti)
    assert len({p.decision_raw for p in rti}) == 1 and rti[0].decision_raw >= 3.0  # raw: no repeat penalty
    assert min(p.decision_score for p in rti) < max(p.decision_score for p in rti)  # the queue score decays
    assert db.page(fetch_chain.norm_key(site.base + "/budget")).decision_target == "finance"


# -- 3. promotion: eligibility, duplicates, caps, labels -----------------------------------------------------
def test_eligibility_rules():
    db = db_with(
        page("home", depth=0, raw=4, target="finance"),
        page("ok", raw=3.5, target="finance"),
        page("low", raw=1.0),  # below threshold, no topic type
        page("never", raw=-1.0),
        page("archived", raw=4, target="finance", copy="archived copy (Wayback)"),
        page("scan", raw=4, target="finance", status=state.SCAN, fmt="scanned PDF"),
        page("old", raw=4, target="finance", status=state.UNSUPPORTED, fmt="Excel (old format)"),
        page("topic", raw=1.0, types="rti_s4"),  # a topic TYPE is eligible below the threshold
        page("doc", raw=3.2, target="finance", fmt="PDF"),
        page("other-host", raw=4, target="finance", url="https://y.gov.in/z"),
    )
    got = go(db)
    assert {e.page.key for e in got.promoted} == {"ok", "topic", "doc"}
    topic = next(e for e in got.promoted if e.page.key == "topic")
    assert topic.by == "topic type" and topic.target.startswith("type:")
    assert "below 3" in db.page("low").promotion and "never-fetch" in db.page("never").promotion
    assert db.page("ok").promotion.startswith("promoted: crawl: site, depth 2, rank ")


def test_duplicates_are_dropped_against_every_kind_of_row_and_never_replaced():
    key = lambda k: fetch_chain.norm_key(f"https://x.gov.in/{k}")  # noqa: E731  (the crawl keys a page by its address)
    db = db_with(*(page(key(k), raw=4, target="finance", url=f"https://x.gov.in/{k}") for k in ("menu", "finder", "team", "human", "new")))
    rows = [
        Source(parastatal_id="X", title="t", url=f"https://x.gov.in/{k}", found_by=fb, human_verified=hv)
        for k, fb, hv in (("menu", "Agent", False), ("finder", "Agent", False), ("team", "Your team", False), ("human", "Agent", True))
    ]
    got = go(db, rows)
    assert [e.page.key for e in got.promoted] == [key("new")] and got.duplicates == 4
    assert "already a Citation Sheet row" in db.page(key("human")).promotion


def test_a_per_target_cap_keeps_fifteen_rti_pages_from_pushing_out_finance():
    rti = [page(f"rti{i}", raw=3.9, target="rti_disclosure", seq=i) for i in range(15)]
    fin = [page(f"fin{i}", raw=3.2, target="finance", seq=100 + i) for i in range(3)]
    got = go(db_with(*rti, *fin), per_target=5)
    targets = [e.target for e in got.promoted]
    assert targets.count("rti_disclosure") == 5 and targets.count("finance") == 3


def test_rows_already_in_the_sheet_count_against_their_target():
    menu = [Source(parastatal_id="X", title="t", url=f"https://x.gov.in/m{i}", notes=f"crawl: menu, rank {i}, target finance.") for i in range(4)]
    got = go(db_with(*(page(f"f{i}", raw=3.5, target="finance") for i in range(5))), menu, per_target=5)
    assert len(got.promoted) == 1 and len(got.cut) == 4


def test_the_per_agency_cap_holds_and_a_cut_page_says_why_with_target_score_and_rank():
    ps = [page(f"p{i}", raw=3.0 + i / 100, target=f"t{i % 8}", seq=i) for i in range(30)]
    db = db_with(*ps)
    got = go(db, per_agency=10, per_target=5)
    assert len(got.promoted) == 10 and len(got.cut) == 20
    cut = db.page(got.cut[0].page.key).promotion
    assert re.fullmatch(r"cut by cap \(per agency 10\): target t\d, raw score 3\.\d+, rank \d+", cut)
    assert got.cut[0].rank > max(e.rank for e in got.promoted if e.rank < got.cut[0].rank)  # ranks keep their gaps


def test_a_cut_topic_page_makes_the_crawl_incomplete_and_all_promoted_keeps_it_complete():
    cov = coverage.Coverage(status=coverage.COMPLETE)
    cov.apply_promotion(15, 40, 45, ["u1"], [])
    assert cov.complete and "55 added to the Citation Sheet (menu 15 + site 40; 1 eligible pages cut by a cap)" in cov.note()
    cov = coverage.Coverage(status=coverage.COMPLETE, readable=60, seconds=60)
    cov.apply_promotion(15, 40, 60, ["u1", "u2"], ["u1"])
    assert not cov.complete and "SITE-CRAWL: incomplete" in cov.note() and "cut by the promotion caps" in cov.note()


# -- 3/6. the label and the merge ------------------------------------------------------------------------
def test_the_site_label_survives_the_human_verified_merge():
    crawled = Source(parastatal_id="X", title="t", url="https://x.gov.in/a", verification_status="Verified",
                     notes="Opened. crawl: site, depth 2, rank 7, target finance.")  # fmt: skip
    human = Source(parastatal_id="X", title="t", url="https://x.gov.in/a", verification_status="Verified",
                   human_verified=True, authority_score=5, notes="Checked by a person.")  # fmt: skip
    (merged,) = dedupe_sources([crawled, human])
    assert merged.human_verified and "crawl: site, depth 2, rank 7, target finance." in merged.notes
    assert merged.notes.count("crawl: site") == 1


# -- the shared budget -----------------------------------------------------------------------------------
def test_the_menu_pass_time_is_taken_off_the_site_crawl_and_pages_never_exceed_the_total():
    now = [0.0]
    budget = run.CrawlBudget(150, 12.0, clock=lambda: now[0])
    base = CrawlConfig(pages=250, minutes=15.0)
    first = budget.deep_config(base)
    assert first.pages == 150 and first.minutes == 12.0
    now[0] = 3 * 60  # the menu pass took three minutes
    second = budget.deep_config(base)
    assert second.minutes == pytest.approx(9.0) and second.pages == 150
    now[0] = 12 * 60
    assert budget.deep_config(base) is None  # nothing left: the site crawl does not start


# -- 1. no page is fetched twice over the network ---------------------------------------------------------
def test_menu_pages_the_site_crawl_reads_again_come_from_the_shared_cache(tmp_path):
    site_pages = {
        "/": html("Home", [("/budget", "Budget"), ("/rti", "RTI")]),
        "/budget": html("Budget", [("/budget/ar", "Annual Report 2024")], menu=False),
        "/rti": html("RTI", [("/rti/4b", "RTI 4(1)(b)")], menu=False),
        "/budget/ar": html("Annual Report"),
        "/rti/4b": html("RTI 4b"),
    }
    from tests.test_fetch_chain import Archive, Renderer, TODAY
    from asics_agent.links.fetch_chain import ChainTools, check_url_staged

    st = dataclasses.replace(get_settings(), staged_fetch=True, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA)
    tools = ChainTools(renderer=Renderer(), wayback=Archive(), sleep=lambda s: None, today=lambda: TODAY, cache_root=tmp_path / "_cache")
    with serve(Site(site_pages)) as site:
        client = httpx.Client(headers={"User-Agent": UA})
        menu = [site.base + "/budget", site.base + "/rti"]
        for url in menu:  # the menu pass: the page check the rows go through
            assert check_url_staged(url, client, tmp_path / "evidence", UA, settings=st, tools=tools).verification_status == "Verified"
        fetch = run.chain_fetcher(st, client, tmp_path / "evidence", tools=tools)
        result, db = run.crawl_agency(
            st, tmp_path, "X", site.base + "/", set(), fetch, config=CrawlConfig(workers=1), citation_urls=[],
            seeds=[Seed(u, "menu") for u in menu],
        )  # fmt: skip
        # promotion's page check again asks for the same pages: still the cache
        for p in db.pages(f"status='{state.DONE}'"):
            check_url_staged(p.url, client, tmp_path / "evidence", UA, settings=st, tools=tools)
    paths = {p: n for p, n in site.counts.items() if p != "/robots.txt"}
    print("real requests per page:", dict(sorted(paths.items())))
    assert result.coverage.readable == 5 and paths and set(paths.values()) == {1}


# -- A. scans are never sent for model reading -------------------------------------------------------------
def test_the_site_crawl_never_queues_a_scan_for_reading_and_lists_it_as_needs_human_read(tmp_path):
    from tests.test_fetch_chain import Archive, Renderer, TODAY
    from asics_agent.links.fetch_chain import ChainTools

    site_pages = {
        "/": html("Home", [("/budget", "Budget")]),
        "/budget": html("Budget", [("/ar.pdf", "Annual report 2023-24")], menu=False),
        "/ar.pdf": Reply(blank_pdf(), ctype="application/pdf"),
    }
    base = dataclasses.replace(get_settings(), staged_fetch=True, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA)
    assert base.scan_reading_budget_usd > 0  # the app setting is on: the menu pass may queue a scan

    def crawl_with(settings, sub):
        scan_reading.reset_run()
        tools = ChainTools(renderer=Renderer(), wayback=Archive(), sleep=lambda s: None, today=lambda: TODAY, cache_root=tmp_path / sub / "_cache")
        with serve(Site(site_pages)) as site:
            client = httpx.Client(headers={"User-Agent": UA})
            fetch = run.chain_fetcher(settings, client, tmp_path / sub / "evidence", tools=tools)
            result, db = run.crawl_agency(settings, tmp_path / sub, "X", site.base + "/", set(), fetch,
                                          config=CrawlConfig(workers=1), citation_urls=[])  # fmt: skip
        return result, db, scan_reading.queued()

    control_settings = dataclasses.replace(base, scan_reading_budget_usd=3.0)
    _, _, queued = crawl_with(control_settings, "control")
    assert queued, "the control crawl should queue the scan: this is the path the site crawl closes"
    closed = dataclasses.replace(base, scan_reading_budget_usd=0.0)  # what links_builder.run_site_crawl passes
    result, db, queued = crawl_with(closed, "closed")
    assert queued == []
    scan = next(p for p in db.pages() if p.url.endswith("ar.pdf"))
    assert scan.status == state.SCAN and "needs human read" in scan.detail
    assert scan.key not in {e.page.key for e in go_all(db).promoted}


def go_all(db):
    return promote.promote(db, [], own_ok=lambda u: True, threshold=3.0, topic_codes=TOPIC, per_target=5, per_agency=40)


# -- Step 1 end to end (practice services, scripted Claude, MockTransport) ----------------------------------
WORDS = " ".join(f"word{i}" for i in range(200))


@pytest.fixture
def deep_site(monkeypatch):
    monkeypatch.setattr("asics_agent.agents.parastatal_discovery.website_status", lambda best, checks: ("confirmed", ""))
    base = practice.SITE
    menu = "".join(f"<li><a href='/{n}'>{t}</a></li>" for n, t in (("about", "About Us"), ("gallery", "Photo Gallery"), ("budget", "Budget"), ("rti", "RTI")))
    site_pages = dict(practice.PAGES)
    site_pages[base] = f"<html><body><nav class='menu'><ul>{menu}</ul></nav><p>{practice.SITE_TEXT}</p><p>{WORDS}</p></body></html>"
    kids = {
        "budget": [("budget/annual-report", "Annual Report 2024"), ("budget/accounts", "Annual Accounts 2023-24")],
        "rti": [("rti/4-1-b", "RTI 4(1)(b) disclosure"), ("rti/pio", "Public Information Officer")],
        "about": [], "gallery": [],
    }
    for name, children in kids.items():
        links = "".join(f"<li><a href='/{h}'>{t}</a></li>" for h, t in children)
        site_pages[f"{base}{name}"] = f"<html><body><div><ul>{links}</ul></div><p>{name} page. {WORDS}</p></body></html>"
        for h, t in children:
            site_pages[f"{base}{h}"] = f"<html><head><title>{t}</title></head><body><p>{t}. {WORDS}</p></body></html>"
    monkeypatch.setattr(practice, "PAGES", site_pages)
    return base


def counting_services(services, tmp_path):
    counts: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt") or url.endswith("sitemap.xml"):
            return httpx.Response(404)
        counts[url] = counts.get(url, 0) + 1
        if url in practice.PAGES:
            return httpx.Response(200, html=practice.PAGES[url])
        return httpx.Response(404)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    settings = dataclasses.replace(services.settings, staged_fetch=True, outputs_root=tmp_path, outputs_dir=services.settings.outputs_dir)
    return dataclasses.replace(services, http=http, settings=settings), counts


def step1(services, **options):
    from asics_agent.agents.sources_master import build_sources_graph

    return build_sources_graph(services).invoke(
        {"city": "sample_city_a", "only_questions": ["UPD 1"], "auto_approve": True}, context=RunOptions(**options)
    )


def crawl_dbs(services):
    return list(Path(services.settings.outputs_dir).rglob("crawl/*.db"))


def test_a_deep_run_adds_labelled_child_pages_and_reads_each_page_over_the_network_once(services, deep_site, tmp_path):
    svc, counts = counting_services(services, tmp_path)
    result = step1(svc, deep_crawl=True)
    rows = [s for s in result["final_sources"] if s.parastatal_id == "SWB"]
    by_url = {s.url: s for s in rows}
    menu_row = by_url[f"{deep_site}budget"]
    child = by_url[f"{deep_site}budget/annual-report"]
    assert "crawl: menu, rank" in menu_row.notes and "sr" not in ""  # the menu label stays
    assert re.search(r"crawl: site, depth 2, rank \d+, target \w+\.", child.notes)
    assert "WEB" in sr.tags_of(child) and child.provenance == "fetched_page" and child.found_by == "Agent"
    home = next(s for s in rows if s.source_type.lower() == "official website")
    assert re.search(r"SITE-CRAWL: (complete|incomplete).*", home.notes)
    assert re.search(r"\d+ added to the Citation Sheet \(menu 4 \+ site \d+; \d+ eligible pages cut by a cap\)", home.notes)
    print("real requests per URL:", dict(sorted(counts.items())))
    assert counts and set(counts.values()) == {1}, counts  # no page fetched twice over the network
    dbs = crawl_dbs(services)
    assert dbs
    con = sqlite3.connect(dbs[0])
    promo = dict(con.execute("SELECT url, promotion FROM pages WHERE promotion != ''").fetchall())
    assert any(v.startswith("promoted: crawl: site") for v in promo.values())


def test_without_the_option_the_rows_are_exactly_the_menu_rows(services, deep_site):
    plain = step1(services)
    off = step1(services, deep_crawl=False)
    urls = lambda r: sorted(s.url for s in r["final_sources"])  # noqa: E731
    assert urls(plain) == urls(off)
    assert f"{deep_site}budget/annual-report" not in urls(plain)
    assert not crawl_dbs(services)


def test_the_option_overrides_the_category_for_one_run_and_the_run_info_says_so(services, deep_site):
    on = dataclasses.replace(services, settings=dataclasses.replace(services.settings, site_crawl=True))
    result = step1(on, deep_crawl=False)  # the run says no: the category's yes does not apply
    assert f"{deep_site}budget/annual-report" not in {s.url for s in result["final_sources"]}


def test_a_proposed_website_never_starts_the_site_crawl(services, deep_site, monkeypatch):
    monkeypatch.setattr("asics_agent.agents.parastatal_discovery.website_status", lambda best, checks: ("proposed", ""))
    calls = []
    real = run.crawl_agency
    monkeypatch.setattr(run, "crawl_agency", lambda *a, **k: calls.append(1) or real(*a, **k))
    result = step1(services, deep_crawl=True)
    assert not calls and not crawl_dbs(services)
    assert f"{deep_site}budget/annual-report" not in {s.url for s in result["final_sources"]}


def test_the_site_crawl_gets_no_team_seed_no_scan_budget_and_the_menu_pages_as_seeds(services, deep_site, monkeypatch):
    seen = {}
    real = run.crawl_agency
    real_fetcher = run.chain_fetcher

    def spy(settings, workspace, pid, home, hosts, fetch, **kw):
        seen.update(kw, scan=settings.scan_reading_budget_usd)
        return real(settings, workspace, pid, home, hosts, fetch, **kw)

    def spy_fetcher(settings, *a, **kw):
        seen["fetcher_scan_budget"] = settings.scan_reading_budget_usd
        return real_fetcher(settings, *a, **kw)

    monkeypatch.setattr(run, "crawl_agency", spy)
    monkeypatch.setattr(run, "chain_fetcher", spy_fetcher)
    step1(services, deep_crawl=True)
    assert seen["citation_urls"] == [] and seen["scan"] == 0 and seen["fetcher_scan_budget"] == 0
    assert {s.how for s in seen["seeds"]} == {"menu"} and len(seen["seeds"]) == 4
    assert seen["config"].pages <= get_settings().site_crawl_pages


def test_a_tiny_agency_cap_cuts_pages_and_says_so_in_site_pages_and_needs_attention(services, deep_site):
    tight = dataclasses.replace(services, settings=dataclasses.replace(services.settings, site_crawl_promote_per_agency=1))
    result = step1(tight, deep_crawl=True)
    con = sqlite3.connect(crawl_dbs(tight)[0])
    cut = [r[0] for r in con.execute("SELECT promotion FROM pages WHERE promotion LIKE 'cut by cap%'")]
    assert cut and all(re.fullmatch(r"cut by cap \(per agency 1\): target \S+, raw score [\d.]+, rank \d+", c) for c in cut)
    notes = " ".join(i.message for i in result["issues"] if "Site crawl" in i.message)
    assert "cut by the caps" in notes


def test_site_pages_has_a_promotion_column_and_it_is_filled(services, deep_site):
    step1(services, deep_crawl=True)
    db = CrawlState(crawl_dbs(services)[0])
    rows = run.site_page_rows(db)
    col = run.SITE_PAGES_COLUMNS.index("Promotion")
    assert run.SITE_PAGES_COLUMNS[-2:] == ("Promotion", "Pagination") and all(len(r) == len(run.SITE_PAGES_COLUMNS) for r in rows)
    assert any(str(r[col]).startswith("promoted: crawl: site") for r in rows)


# -- the run option, the flag, the summary, the cost line --------------------------------------------------
def test_the_option_flag_and_summary_exist(services, deep_site, tmp_path):
    assert RunOptions().deep_crawl is None
    assert "--deep-crawl" in Path("scripts/run_pipeline.py").read_text(encoding="utf-8")
    app = Path("app.py").read_text(encoding="utf-8")
    assert app.count("deep_crawl") >= 3 and "Also crawl each confirmed website deeply" in app
    step1(services, deep_crawl=True)
    summary = next(Path(services.settings.outputs_dir).rglob("sources_summary.json")).read_text(encoding="utf-8")
    assert '"deep_crawl": true' in summary


def test_the_cost_estimate_shows_the_ceiling_and_the_scan_rule_only_when_the_deep_crawl_is_on():
    st = get_settings()
    off = costs.estimate(st, 1, 2)
    on = costs.estimate(st, 1, 2, deep_crawl=True)
    text = " ".join(on.extra_lines)
    assert "up to 40 deep pages per agency" in text and "$0.027 per page" in text and "up to $2.16 for 2 agencies" in text
    assert "never sends scanned PDFs" in text
    assert "deep pages" not in " ".join(off.extra_lines)
    assert on.usd == off.usd  # a ceiling, not in the total


def test_nothing_in_the_feed_reads_the_team_links_or_an_evaluation_file():
    for mod in (promote, run, coverage):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        assert "eval_set" not in src and "eval_expected_sites" not in src
    src = Path(links_builder.__file__).read_text(encoding="utf-8")
    assert "citation_urls=[]" in src
