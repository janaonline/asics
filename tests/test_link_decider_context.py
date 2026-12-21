"""Step 1 of the model-led link choosing: what a decider is given (question text and methodology, depth, language)
and the one-ask-per-page hook (decide_many). No model, no network beyond the loopback site."""

import dataclasses

import httpx
import pytest

from asics_agent.categories import load_bank
from asics_agent.config import get_settings
from asics_agent.crawl import decide, pages, run
from asics_agent.crawl.crawler import CrawlConfig, Crawler
from asics_agent.crawl.state import CrawlState
from asics_agent.links import accessibility, fetch_chain
from tests.localsite import Site, html, serve

UA = "test-agent ASICS-link-check/1.0"
MENU = [("/rti", "Right to Information"), ("/budget", "Budget and accounts"), ("/about", "Board of Directors")]


@pytest.fixture(autouse=True)
def clean_state():
    accessibility._robots_cache.clear()
    fetch_chain._slots.clear()
    fetch_chain.CLOCK.begin()
    yield


def test_language_of_names_the_script_of_a_link_text():
    assert pages.language_of("ಬಜೆಟ್ ಮತ್ತು ಲೆಕ್ಕಪತ್ರ") == "kannada"
    assert pages.language_of("सूचना का अधिकार") == "devanagari"
    assert pages.language_of("ସୂଚନା ଅଧିକାର") == "odia"
    assert pages.language_of("Annual report 2024") == "english"
    assert pages.language_of("2024 - 25") == ""


def test_a_link_has_depth_title_and_language_fields_that_default_to_empty():
    lk = pages.PageLink("https://x.gov.in/a", "A", True, 0, pages.classify("A", "https://x.gov.in/a"))
    assert (lk.depth, lk.title, lk.language) == (0, "", "")


def test_the_question_context_has_no_questions_until_the_bank_is_added():
    assert decide.QuestionContext.from_requirements().questions == ()


def test_the_bank_gives_every_scored_question_with_its_text_and_methodology():
    bank, _ = load_bank(get_settings())
    infos = decide.questions_from_bank(bank)
    assert 50 <= len(infos) <= len(bank)
    assert all(i.code and i.text for i in infos)
    assert all(i.methodology for i in infos)
    assert not {c for c, q in bank.items() if q.is_rollup} & {i.code for i in infos}
    qctx = decide.QuestionContext.from_requirements().with_questions(infos)
    assert len(qctx.questions) == len(infos) and qctx.tag_counts  # the old parts are kept


def test_decide_many_matches_deciding_one_by_one():
    d = decide.load_decider()
    links = [
        pages.PageLink(f"https://x.gov.in/{w}", w, True, i, pages.classify(w, f"https://x.gov.in/{w}"))
        for i, w in enumerate(["budget", "budget statement", "rti", "gallery"])
    ]
    qctx = decide.QuestionContext.from_requirements()
    one, sctx = [], decide.SiteContext()
    for lk in links:
        x = d.decide(lk, qctx, sctx)
        sctx.note(x)
        one.append(x)
    assert decide.decide_many(d, links, qctx, decide.SiteContext()) == one


def test_decide_many_uses_the_deciders_own_method_and_checks_its_length():
    class Many:
        threshold = 3.0

        def decide(self, *a):  # pragma: no cover
            raise AssertionError("decide must not be used")

        def decide_many(self, links, q, s):
            return [decide.Decision(3.5, 0.8, "x", "model", "T") for _ in links]

    links = [pages.PageLink("https://x.gov.in/a", "a", True, 0, pages.Typed())]
    sctx = decide.SiteContext()
    out = decide.decide_many(Many(), links, decide.QuestionContext(), sctx)
    assert out[0].source == "model" and sctx.taken == {"T": 1}  # counted against its target
    Many.decide_many = lambda self, links, q, s: []
    with pytest.raises(decide.LinkDeciderError):
        decide.decide_many(Many(), links, decide.QuestionContext(), decide.SiteContext())


def test_the_crawler_asks_once_per_page_and_gives_depth_and_language(tmp_path):
    asked = []

    class Fake:
        threshold = 3.0
        empty = False

        def decide(self, link, q, s):
            return decide.Decision(0.0, 0.1, "one", "rules")

        def decide_many(self, links, q, s):
            asked.append([(lk.url.rsplit("/", 1)[-1], lk.depth, lk.language) for lk in links])
            return [decide.Decision(3.2, 0.9, "m", "model", "T") for _ in links]

    menu = [*MENU, ("/k", "ಬಜೆಟ್")]
    pgs = {"/": html("Home", menu)}
    for h, t in menu:
        pgs[h] = html(t)
    settings = dataclasses.replace(
        get_settings(), staged_fetch=False, outputs_dir=tmp_path, outputs_root=tmp_path, user_agent=UA
    )
    with serve(Site(pgs)) as site:
        client = httpx.Client(headers={"User-Agent": UA})
        fetch = run.chain_fetcher(settings, client, tmp_path / "evidence")
        db = CrawlState(tmp_path / "crawl.db")
        Crawler(db, site.base + "/", set(), fetch, CrawlConfig(workers=1), sleep=lambda s: None, decider=Fake()).run()
    assert len(asked[0]) == 4  # the home page's four links in one ask
    assert {(u, d) for u, d, _ in asked[0]} == {("rti", 1), ("budget", 1), ("about", 1), ("k", 1)}
    assert dict((u, lang) for u, _, lang in asked[0])["k"] == "kannada"
    assert db.page(next(p.key for p in db.pages() if p.url.endswith("/rti"))).decision_target == "T"
