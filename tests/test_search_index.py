"""The local search index (crawl/index.py): BM25 order, agency and State scoping, locations, rebuild."""

import pytest

from asics_agent.crawl.index import Document, FtsIndex, passages_of

BUDGET = (
    "The Board approved the annual budget for 2023-24 including capital expenditure on water mains. "
    * 8
)
RTI = "Section 4 disclosures: the Public Information Officer is the Secretary. " * 8
PDF = "[page 1]\nBoard minutes and attendance.\n\n[page 2]\nThe annual budget was discussed at length.\n"


@pytest.fixture
def idx():
    i = FtsIndex(":memory:")
    i.add(
        Document(
            "https://a.example/budget", BUDGET, "AAA", "Karnataka", "Budget 2023-24", "plain HTTP"
        )
    )
    i.add(Document("https://a.example/rti", RTI, "AAA", "Karnataka", "RTI", "browser-rendered"))
    i.add(Document("https://b.example/budget", BUDGET, "BBB", "Odisha", "Budget", "plain HTTP"))
    i.add(
        Document(
            "https://a.example/minutes.pdf",
            PDF,
            "AAA",
            "Karnataka",
            "Minutes",
            "ARCHIVED 2026-01-02",
        )
    )
    return i


def test_search_returns_passages_with_url_mark_and_location_best_first(idx):
    hits = idx.search("annual budget", agency="AAA")
    assert hits[0].url == "https://a.example/budget" and hits[0].copy_type == "plain HTTP"
    assert hits[0].score >= hits[-1].score
    pdf = next(h for h in hits if h.url.endswith("minutes.pdf"))
    assert pdf.location == "page 2" and pdf.copy_type.startswith("ARCHIVED")


def test_search_is_scoped_to_an_agency_and_a_state(idx):
    assert {h.url for h in idx.search("budget", agency="BBB")} == {"https://b.example/budget"}
    assert {h.agency for h in idx.search("budget", state="Karnataka")} == {"AAA"}
    assert idx.search("budget", agency="CCC") == []


def test_a_query_with_odd_characters_does_not_break_the_search(idx):
    assert idx.search('"annual" AND (budget) NEAR/3 *', agency="AAA")
    assert idx.search("   ") == []


def test_adding_a_document_again_replaces_it_and_rebuild_starts_clean(idx):
    idx.add(
        Document(
            "https://a.example/rti", "Completely different words about tariffs.", "AAA", "Karnataka"
        )
    )
    assert idx.search("disclosures", agency="AAA") == []
    assert idx.search("tariffs", agency="AAA")
    n = idx.rebuild([Document("https://z.example/x", "only this", "ZZZ")])
    assert n == 1 and idx.search("budget") == [] and idx.stats()["documents"] == 1


def test_passages_are_about_120_words_and_keep_page_numbers():
    parts = passages_of("word " * 300)
    assert [loc for loc, _ in parts] == ["part 1", "part 2", "part 3"] and len(
        parts[0][1].split()
    ) == 120
    assert [loc for loc, _ in passages_of(PDF)] == ["page 1", "page 2"]


# -- keys unique across cities and States, and where each passage came from -----------------------------
def two_bdas():
    i = FtsIndex(":memory:")
    water = "The authority published its annual budget and the tariff for water connections. " * 6
    i.add(Document("https://bdakarnataka.in/budget", BUDGET, "BDA", "Karnataka", "Budget", "plain HTTP",
                   "Bengaluru", "own_site"))  # fmt: skip
    i.add(Document("https://bda.odisha.example/budget", water + "budget", "BDA", "Odisha", "Budget", "plain HTTP",
                   "Bhubaneswar", "own_site"))  # fmt: skip
    # the same address held for both agencies keeps one copy each: a document is replaced only inside its key
    i.add(
        Document(
            "https://shared.gov.in/act",
            BUDGET,
            "BDA",
            "Karnataka",
            "Act",
            "",
            "Bengaluru",
            "official_external",
        )
    )
    i.add(
        Document(
            "https://shared.gov.in/act",
            water + "budget",
            "BDA",
            "Odisha",
            "Act",
            "",
            "Bhubaneswar",
            "official_external",
        )
    )
    i.add(
        Document(
            "https://news.example/budget",
            BUDGET,
            "BDA",
            "Karnataka",
            "News",
            "",
            "Bengaluru",
            "citation_sheet",
        )
    )
    return i


def test_two_agencies_with_the_same_code_in_two_cities_stay_apart():
    i = two_bdas()
    ka = i.search("annual budget", agency="BDA", city="Bengaluru")
    od = i.search("annual budget", agency="BDA", city="Bhubaneswar")
    assert {h.city for h in ka} == {"Bengaluru"} and {h.state for h in ka} == {"Karnataka"}
    assert {h.city for h in od} == {"Bhubaneswar"} and {h.state for h in od} == {"Odisha"}
    # the same URL indexed for both keeps both copies (the second add did not replace the first)
    assert (
        len(
            [
                h
                for h in i.search("budget", agency="BDA", limit=50)
                if h.url == "https://shared.gov.in/act"
            ]
        )
        == 2
    )
    assert i.stats()["agencies"] == 2


def test_a_search_for_an_absence_decision_can_keep_only_the_agencys_own_site():
    i = two_bdas()
    own = i.search("annual budget", agency="BDA", city="Bengaluru", origin="own_site")
    assert {h.origin for h in own} == {"own_site"} and {h.url for h in own} == {
        "https://bdakarnataka.in/budget"
    }
    everything = i.search("annual budget", agency="BDA", city="Bengaluru")
    assert {h.origin for h in everything} == {"own_site", "official_external", "citation_sheet"}
    assert i.stats()["by_origin"]["own_site"] >= 2


def test_origin_of_tells_the_agencys_own_site_from_other_official_sites_and_copies():
    from asics_agent.crawl.index import origin_of

    own = {"bdakarnataka.in"}
    assert origin_of("https://bdakarnataka.in/x", own) == "own_site"
    assert (
        origin_of("https://grievance.bdakarnataka.in/y", own) == "own_site"
    )  # a sub-domain of its site
    assert origin_of("https://www.bdakarnataka.in/x", own) == "own_site"
    assert origin_of("https://dpar.karnataka.gov.in/z", own) == "official_external"
    assert origin_of("https://www.thehindu.com/a", own) == "citation_sheet"


def test_an_index_of_the_first_version_is_rebuilt_not_misread(tmp_path):
    import sqlite3

    path = tmp_path / "index.db"
    old = sqlite3.connect(path)
    old.execute("CREATE VIRTUAL TABLE passages USING fts5(text, url UNINDEXED, agency UNINDEXED)")
    old.commit()
    old.close()
    i = FtsIndex(path)
    i.add(Document("https://a.example/x", "water tariff", "A", "S", "t", "", "C", "own_site"))
    assert i.search("tariff", city="C")[0].origin == "own_site"
