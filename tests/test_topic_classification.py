"""Page types (crawl/pages.py, data/priority_pages.yaml): phrases not single words, link text and titles above
the address, generic words are not keywords, native scripts, headings, and the Haiku batch (no call)."""

import json

from asics_agent.crawl import native, pages
from asics_agent.crawl.state import DONE, CrawlState, Page


def types(text="", url="https://a.example/", title="", heading=""):
    return pages.classify(text, url, title, heading).types


def test_generic_single_words_are_not_keywords():
    for generic in (
        "About us",
        "Act",
        "Policy",
        "Home",
        "Download",
        "View",
    ):
        assert types(generic, "https://a.example/x") == [], generic


def test_a_generic_word_counts_only_as_the_whole_menu_text():
    # a menu tab that reads just "Services" is a services page; the word inside a longer text is not
    assert types("Services") == ["services"] and types("Board") == ["board_officers"]
    assert types("Customer services desk timings") == []
    assert types("Rules for using the photo gallery") == []
    assert (
        types("", title="Rules | Some Agency") == []
    )  # a title is only "whole" when it is the whole title


def test_phrases_in_the_link_text_or_title_type_a_page():
    assert types("Right to Information") == ["rti_s4"]
    assert types("Citizen's Charter") == ["services"]
    assert types("Annual Report 2023-24") == ["finance_budget"]
    assert types("Download", title="Board of Directors") == ["board_officers"]
    assert types("Budget") == ["finance_budget"]


def test_an_address_phrase_counts_but_an_address_word_does_not():
    assert types("Download", "https://a.example/uploads/annual-report-2024.pdf") == [
        "finance_budget"
    ]
    assert types("Download", "https://a.example/pdf/RTI Act section 4-1-b/4(1)(b)viii.pdf") == [
        "rti_s4"
    ]
    assert types("Download", "https://a.example/rti/index") == []  # "rti" alone in an address
    assert types("View", "https://a.example/storage/YearlyReport.pdf") == [
        "finance_budget"
    ]  # CamelCase split
    assert types("View", "https://a.example/storage/Notes_final.pdf") == []


def test_link_text_outranks_the_address():
    t = pages.classify("Right to Information", "https://a.example/annual-report")
    assert t.types[0] == "rti_s4" and t.scores["rti_s4"] > t.scores["finance_budget"]


def test_the_first_heading_types_a_page_whose_link_text_said_nothing():
    html = "<html><body><h1>Citizen Charter 2025</h1></body></html>"
    assert types("Read more", heading=pages.heading_of(html)) == ["services"]
    doc = "SOURCE URL: x\n\n[page 1]\nAnnual Administrative Report\n2023-24\n\n[page 2]\nmore"
    assert pages.heading_of("", doc).startswith("Annual Administrative Report")


def test_native_script_words_type_a_menu_link():
    assert types("सूचना का अधिकार") == ["rti_s4"]
    assert types("ಮಂಡಳಿ") == []  # "board" alone is in the agency's name on every page


def test_a_topic_type_is_a_zero_gate_type_and_the_others_are_not():
    rules = pages.load_rules()
    assert set(rules.topic_codes) == {
        "rti_s4",
        "finance_budget",
        "services",
        "grievance",
        "board_officers",
        "rules_acts",
    }
    assert (
        pages.classify("Tender notice").types == ["tenders"]
        and not pages.classify("Tender notice").topic
    )


def test_the_haiku_batch_is_built_without_a_call(tmp_path):
    db = CrawlState(tmp_path / "c.db")
    f = tmp_path / "p.txt"
    f.write_text("SOURCE URL: u\n\nಕೆಲವು ಪುಟ ವಿವರಗಳು " * 5)
    db.add(
        Page(
            key="a/1",
            url="https://a.example/1",
            host="a.example",
            anchor="ವಿವರ",
            status=DONE,
            non_english=1,
            content_path=str(f),
            title="ಪುಟ",
        )
    )
    db.add(
        Page(
            key="a/2",
            url="https://a.example/2",
            host="a.example",
            anchor="RTI",
            status=DONE,
            non_english=1,
            page_types="rti_s4",
        )
    )
    items = native.candidates(db)
    assert [i.url for i in items] == ["https://a.example/1"]  # only the untyped native-script page
    text = native.request_text(items)
    assert "claude-haiku-5-5" in text and "rti_s4: RTI s.4 disclosures" in text and "ವಿವರ" in text
    assert native.estimate(items)["usd"] < 0.05
    typed = native.parse(
        json.dumps({"results": [{"id": 1, "types": ["grievance", "not_a_type"]}]}), items
    )
    assert typed == {"a/1": ["grievance"]}
    assert native.apply(db, typed) == 1
    p = db.page("a/1")
    assert p.page_types == "grievance" and p.topic == 1 and p.via == "model" and p.status == DONE
