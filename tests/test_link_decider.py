"""The link decision hook (crawl/decide.py), version 1: rules only. Free: no network, no model."""

import dataclasses
import re
from pathlib import Path

import pytest

from asics_agent.config import Settings, get_settings
from asics_agent.crawl import decide, pages
from asics_agent.crawl.crawler import CrawlConfig, Crawler
from asics_agent.crawl.state import CrawlState
from asics_agent.links import accessibility, fetch_chain
from asics_agent.crawl import run
from tests.localsite import Site, html, serve

import httpx

UA = "test-agent ASICS-link-check/1.0"
QCTX = decide.QuestionContext.from_requirements()


def link(text="", url="https://example.gov.in/x", menu=True):
    return pages.PageLink(url, text, menu, 0, pages.classify(text, url))


@pytest.fixture(autouse=True)
def clean_state():
    accessibility._robots_cache.clear()
    fetch_chain._slots.clear()
    fetch_chain.CLOCK.begin()
    yield


# -- the interface and the setting ---------------------------------------------------------------------
def test_decision_has_score_confidence_reason_and_source():
    d = decide.load_decider().decide(link("Budget"), QCTX, decide.SiteContext())
    assert d.score >= 3 and 0 < d.confidence <= 1 and d.reason and d.source == "rules"


def test_the_default_setting_is_rules():
    default = next(f.default for f in dataclasses.fields(Settings) if f.name == "link_decider")
    assert default == "rules" and get_settings().link_decider == "rules"
    assert isinstance(decide.make_decider("rules"), decide.RulesDecider)


@pytest.mark.parametrize("name", ["model", "gemini", ""])
def test_model_and_unknown_deciders_fail_with_a_clear_message(name):
    with pytest.raises(decide.LinkDeciderError, match="rules"):
        decide.make_decider(name)


# -- the rule table ------------------------------------------------------------------------------------
def test_the_rule_table_has_the_eleven_framework_targets_and_their_families():
    d = decide.load_decider()
    assert len(d.targets) == 11
    assert {t.family for t in d.targets} == set("ABCDE")  # F (facts over time) has no website target
    assert all(t.words and t.url_words and t.serves for t in d.targets)
    assert {"news", "galleries", "careers", "archives", "tender documents"} <= set(d.never)


def test_each_target_matches_its_own_first_link_word():
    d = decide.load_decider()
    for t in d.targets:
        word = next(w for w in t.words if w not in d.generic)  # a generic word alone no longer scores
        got = d.decide(link(word, "https://example.gov.in/p"), QCTX, decide.SiteContext())
        assert got.target == t.code and got.score >= d.threshold, t.code


def test_questions_that_need_a_target_raise_its_score():
    d = decide.load_decider()
    empty = decide.QuestionContext()
    with_q = d.decide(link("Budget"), QCTX, decide.SiteContext()).score
    without = d.decide(link("Budget"), empty, decide.SiteContext()).score
    assert with_q > without == 3.0


def test_a_link_with_no_target_word_scores_zero_with_low_confidence():
    d = decide.load_decider().decide(link("Welcome message"), QCTX, decide.SiteContext())
    assert d.score == 0 and d.confidence <= 0.2


def test_a_repeat_for_the_same_target_scores_lower():
    dec, ctx = decide.load_decider(), decide.SiteContext()
    first = dec.decide(link("RTI"), QCTX, ctx)
    ctx.note(first)
    assert dec.decide(link("RTI 4(1)(b)"), QCTX, ctx).score < first.score


# -- confidence ----------------------------------------------------------------------------------------
def test_confidence_is_lower_when_only_the_address_matches():
    dec = decide.load_decider()
    text = dec.decide(link("Budget", "https://example.gov.in/a"), QCTX, decide.SiteContext())
    url = dec.decide(link("Details", "https://example.gov.in/budget"), QCTX, decide.SiteContext())
    assert url.score >= 2 and url.confidence < text.confidence and url.score < text.score


def test_confidence_is_lower_for_native_script_text():
    dec = decide.load_decider()
    native = dec.decide(link("सूचना का अधिकार"), QCTX, decide.SiteContext())
    assert native.target == "rti_disclosure" and native.confidence < 0.9


# -- never fetch, never skip ---------------------------------------------------------------------------
def test_never_fetch_links_rank_last_and_are_not_dropped():
    links = [link("Photo Gallery"), link("News and Events"), link("Careers"), link("Budget"), link("Welcome")]
    ranked = decide.rank(links, decide.load_decider(), QCTX)
    assert len(ranked) == len(links) and ranked[0][0].text == "Budget"
    assert [d.score < 0 for _, d in ranked] == [False, False, True, True, True]


def test_a_tender_listing_is_not_a_tender_document():
    d = decide.load_decider().decide(link("Tenders"), QCTX, decide.SiteContext())
    assert d.score > 0 and d.target == "notices_tenders"


def test_nothing_above_the_threshold_gives_the_fallback_order_never_a_skip():
    dec = decide.load_decider()
    ranked = decide.rank([link("Welcome"), link("Gallery")], dec, QCTX)
    assert decide.fallback_steps(ranked, dec.threshold) == [
        "sitemap seeds", "site search (corroborate.py)", "shallow breadth-first", "no matching link found",
    ]  # fmt: skip
    assert len(ranked) == 2
    assert decide.fallback_steps(decide.rank([link("RTI")], dec, QCTX), dec.threshold) == []


def test_the_hook_reads_no_team_links_evaluation_files_or_names():
    src = Path(decide.__file__).read_text(encoding="utf-8").lower()
    for word in ("eval_set", "eval_expected", "citation", "human_source", "bengaluru", "bhubaneswar", "bwssb", "bmtc", "watco", "crut"):
        assert word not in src, word


# -- the crawl order -----------------------------------------------------------------------------------
MENU = [("/news/1", "News"), ("/gallery", "Photo Gallery"), ("/budget", "Budget"), ("/rti", "RTI")]


def crawl_order(tmp_path, decider="absent"):
    pgs = {"/": html("Home", MENU)}
    for h, t in MENU:
        pgs[h] = html(t)
    settings = dataclasses.replace(
        get_settings(), staged_fetch=False, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA
    )
    kwargs = {} if decider == "absent" else {"decider": decider}
    with serve(Site(pgs)) as site:
        client = httpx.Client(headers={"User-Agent": UA})
        fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
        db = CrawlState(tmp_path / "crawl.db")
        Crawler(db, site.base + "/", set(), fetch, CrawlConfig(workers=1), sleep=lambda s: None, **kwargs).run()
    return [p for p in site.log if p != "/"]


def test_the_crawl_order_is_unchanged_when_the_hook_is_off_or_the_table_is_empty(tmp_path):
    base = crawl_order(tmp_path / "a")
    assert crawl_order(tmp_path / "b", None) == base
    assert crawl_order(tmp_path / "c", decide.RulesDecider((), ())) == base


def test_with_the_hook_on_never_fetch_links_come_last(tmp_path):
    order = crawl_order(tmp_path / "d", decide.load_decider())
    assert set(order[:2]) == {"/budget", "/rti"} and set(order[2:]) == {"/news/1", "/gallery"}
