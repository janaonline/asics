"""The link decision hook (crawl/decide.py) ranking the menu crawl (links/crawl.py::plan_crawl). Free: no network, no model.

The pages and names here are made up; no word is taken from a city's pages, the team's links or an evaluation file."""

import dataclasses
import re
from pathlib import Path

import pytest

from asics_agent import categories
from asics_agent.agents.common import dedupe_sources
from asics_agent.config import get_settings
from asics_agent.crawl import decide, pages
from asics_agent.links import crawl
from asics_agent.models import Source
from tests.test_step1_requirements import _home_note, site_with_menu  # noqa: F401  (fixture)

HOME = "https://www.example-board.in/"
QCTX = decide.QuestionContext.from_requirements()
OLD_SORT = lambda menu: sorted(menu, key=lambda link: (not link.topic, link.order))  # noqa: E731


def menu_page(*items):
    lis = "".join(f"<li><a href='{h}'>{t}</a></li>" for h, t in items)
    return f"<html><body><nav class='menu'><ul>{lis}</ul></nav></body></html>"


MENU = [
    ("/recruitment", "Recruitment Notification"),
    ("/news", "News and Events"),
    ("/contact", "Contact Us"),
    ("/policy", "Copyright Policy"),
    ("/privacy", "Privacy Policy"),
    ("/budget", "Budget"),
    ("/rti", "RTI"),
    ("/org", "Organization Chart"),
    ("/water", "Water Policy"),
    ("/tariff-regs", "Tariff Regulations"),
    ("/rr", "Rules and Regulations"),
]


def score(text, url="https://example.gov.in/x", names=()):
    lk = pages.PageLink(url, text, True, 0, pages.classify(text, url))
    return decide.load_decider().decide(lk, QCTX, decide.SiteContext(agency_names=names))


def selected(html, cap=50, decider="rules"):
    d = decide.make_decider("rules") if decider else None
    return crawl.plan_crawl(html, HOME, cap, d, QCTX)


# -- off = the old picks, exactly -----------------------------------------------------------------------
def test_without_a_decider_the_old_ranking_runs_unchanged():
    html = menu_page(*MENU)
    plan = crawl.plan_crawl(html, HOME, 6)
    menu = [link for link in crawl.extract_links(html, HOME) if link.in_menu]
    assert plan.selected == OLD_SORT(menu)[:6] and plan.origin == {}
    assert crawl.origin_label(plan, plan.selected[0].url) == ""


def test_with_the_hook_a_budget_page_beats_a_recruitment_page_and_never_fetch_is_last_not_dropped():
    plan = selected(menu_page(*MENU))
    order = [link.text for link in plan.selected]
    assert order.index("Budget") < order.index("Recruitment Notification")
    assert order[-1] in {"Recruitment Notification", "News and Events"}
    assert len(order) == len(MENU)  # nothing dropped
    assert plan.menu_links == len(MENU)


def test_the_cap_still_makes_a_long_menu_incomplete():
    plan = selected(menu_page(*MENU), cap=5)
    assert len(plan.selected) == 5 and not plan.possible and "more than the cap of 5" in plan.reason
    note = crawl.crawl_note(plan, captured=5)
    assert note.startswith("SITE-CRAWL: incomplete")


def test_the_plan_records_rank_and_target_and_the_label_reads_as_asked():
    plan = selected(menu_page(*MENU))
    first = plan.selected[0]
    rank, target, sc = plan.origin[first.url]
    assert rank == 1 and target and sc >= 3
    assert crawl.origin_label(plan, first.url) == f"crawl: menu, rank 1, target {target}"


# -- the generic-word rule ------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["Copyright Policy", "Privacy Policy", "Privacy Policies", "Contact Us", "Vision and Mission"])
def test_a_generic_word_alone_scores_nothing(text):
    assert score(text).score < 3


@pytest.mark.parametrize("text", ["Water Policy", "Tariff Regulations", "Transport Policy", "Fare Rules", "Procurement Policy"])
def test_a_generic_word_next_to_a_specific_word_scores(text):
    assert score(text).score >= 3


def test_two_generic_words_together_count():
    assert score("Rules and Regulations").score >= 3 and score("Acts and Rules").score >= 3


def test_a_four_digit_year_qualifies_a_generic_word_in_the_text_or_the_address():
    assert score("Vision Document 2050").score >= 3
    assert score("Notification", "https://x.gov.in/act-1964").score >= 3  # address
    assert score("Copyright Policy", "https://x.gov.in/38/copyright-policy/en").score < 3
    assert score("Act", "https://x.gov.in/12345/act").score < 3  # not a year


def test_the_agency_name_from_the_run_data_qualifies_a_generic_word():
    names = ("Example Trust", "EXT")  # made up, handed in by the caller, written nowhere in the rules
    assert score("Example Trust Act, 1964", names=names).score >= 3
    assert score("Example Trust Act", names=names).score >= 3
    assert score("The Act", "https://x.gov.in/example-trust-act-1964", names=names).score >= 3
    assert score("Example Trust Act", "https://x.gov.in/x").score < 3  # no name given: generic alone
    assert score("Governing Act", names=names).score < 3  # another agency's name does not qualify
    # the host name of the site is the agency's name on every link, so it must not qualify a generic word
    assert score("Copyright Policy", "https://ext.gov.in/38/copyright-policy/en", names=("EXT",)).score < 3


def test_the_agency_name_is_not_written_in_the_rules_or_the_code():
    src = (Path(decide.__file__)).read_text(encoding="utf-8") + decide.RULES_PATH.read_text(encoding="utf-8")
    for name in ("bwssb", "bmtc", "bangalore", "bengaluru", "karnataka"):
        assert name not in src.lower()


def test_simple_plurals_match_both_ways():
    assert score("Tender").score >= 3 and score("Complaints").score >= 3 and score("Annual Reports").score >= 3
    assert score("News").score < 0 and score("New connection").score < 3  # "news" never turns into "new"


def test_administrative_report_is_a_recorded_variant_of_administration_report():
    d = score("Annual Administrative Report")
    assert d.score >= 3 and d.target == "annual_report"
    assert "variant" in decide.RULES_PATH.read_text(encoding="utf-8")


# -- the setting ----------------------------------------------------------------------------------------
def test_link_decider_is_read_from_the_category_file_and_an_unknown_value_falls_back(tmp_path):
    src = Path("agent_setup/categories/parastatal.md").read_text(encoding="utf-8")
    assert re.search(r"^link_decider: rules$", src, re.M)
    assert get_settings().link_decider == "rules"
    for value, expect in (("off", "off"), ("rules", "rules"), ("gemini", "rules"), ("", "rules")):
        folder = tmp_path / (value or "empty")
        (folder / "categories").mkdir(parents=True)
        (folder / "categories" / "parastatal.md").write_text(
            src.replace("link_decider: rules", f"link_decider: {value}"), encoding="utf-8"
        )
        settings = dataclasses.replace(get_settings(), agent_setup_dir=folder)
        assert categories.category_settings(settings, "parastatal").link_decider == expect


def test_the_model_decider_still_refuses_with_a_clear_message():
    with pytest.raises(decide.LinkDeciderError, match="rules"):
        decide.make_decider("model")


# -- the hook reads no team link and no evaluation file ---------------------------------------------------
def test_the_hook_and_the_menu_crawl_read_no_evaluation_file_and_no_team_link():
    for mod in (decide, crawl):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        assert "eval_set" not in src and "eval_expected_sites" not in src
        assert "known_sources" not in src and "found_by" not in src


# -- the origin label survives the merge of two rows for one address ---------------------------------------
def _row(notes, status, human=False):
    return Source(parastatal_id="X", title="t", url="https://example-board.in/budget", notes=notes,
                  verification_status=status, human_verified=human, authority_score=1)


def test_the_human_verified_row_merge_keeps_the_origin_label():
    crawled = _row("Opened. crawl: menu, rank 3, target finance.", "Verified")
    human = _row("Checked by a person.", "Verified", human=True)
    human = human.model_copy(update={"authority_score": 5})  # the human row wins the merge
    (merged,) = dedupe_sources([crawled, human])
    assert merged.human_verified and "crawl: menu, rank 3, target finance." in merged.notes
    (again,) = dedupe_sources([merged, human])  # no doubling
    assert again.notes.count("crawl: menu") == 1


# -- the Step 1 flow --------------------------------------------------------------------------------------
def _run(services, **settings):
    from asics_agent.agents.sources_master import build_sources_graph

    s = dataclasses.replace(services, settings=dataclasses.replace(services.settings, **settings))
    return build_sources_graph(s).invoke(
        {"city": "sample_city_a", "only_questions": ["UPD 1"], "auto_approve": True}
    )


def test_a_crawled_row_carries_its_origin_in_notes_and_off_removes_it(services, site_with_menu):  # noqa: F811
    on = _run(services, link_decider="rules")
    row = next(s for s in on["final_sources"] if s.url == f"{site_with_menu}budget")
    assert re.search(r"crawl: menu, rank \d+, target \w+\.", row.notes)
    off = _run(services, link_decider="off")
    row = next(s for s in off["final_sources"] if s.url == f"{site_with_menu}budget")
    assert "crawl: menu" not in row.notes
    assert "SITE-CRAWL: complete, 4 of 4" in _home_note(on) and "SITE-CRAWL: complete, 4 of 4" in _home_note(off)


def test_a_proposed_website_is_never_ranked_or_crawled(services, site_with_menu, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "asics_agent.agents.parastatal_discovery.website_status", lambda best, checks: ("proposed", "")
    )
    calls = []
    real = crawl.plan_crawl
    monkeypatch.setattr(crawl, "plan_crawl", lambda *a, **k: calls.append(a) or real(*a, **k))
    result = _run(services, link_decider="rules")
    assert not calls
    assert f"{site_with_menu}budget" not in {s.url for s in result["final_sources"]}
