"""The slug-tolerant key (EVALUATION ONLY): the Eval page's citation comparison and the link replay scorer show it
as a separate state beside the exact one. The exact headline never changes. Made-up data only: no network, no model."""

from asics_agent import eval_link_replay as evl
from asics_agent import eval_view as ev
from asics_agent import link_replay as lr
from tests.test_eval_sections import ROWS, rd_with
from tests.test_review_followups import _source

H = "https://bwssb.karnataka.gov.in"


# -- the key -------------------------------------------------------------------------------------------------------
def test_a_numbered_page_matches_in_any_case_with_spaces_or_hyphens_and_with_or_without_en():
    want = ev.tolerant_key(f"{H}/160/right-to-information-act")
    for same in (
        f"{H}/160/Right%20to%20information%20Act/en",
        f"{H}/160/Right to information Act/",
        f"{H}/160/right_to_information_act/en",
        f"http://www.bwssb.karnataka.gov.in/160/RIGHT-TO-INFORMATION-ACT",
    ):
        assert ev.tolerant_key(same) == want


def test_the_page_number_the_query_and_the_language_still_tell_pages_apart():
    base = ev.tolerant_key(f"{H}/160/right-to-information-act/en")
    assert ev.tolerant_key(f"{H}/161/right-to-information-act/en") != base  # another page number
    assert ev.tolerant_key(f"{H}/160/right-to-information-act/kn") != base  # Kannada is not English
    a = "https://bdakarnataka.in/departments?sectionKey=finance&subSectionId=s_1"
    b = "https://bdakarnataka.in/departments?sectionKey=town-planning&subSectionId=s_2"
    assert ev.tolerant_key(a) != ev.tolerant_key(b) and ev.tolerant_key(a) == ev.tolerant_key(a + "#x")


def test_a_file_only_ignores_percent_20_versus_a_space_never_case_or_underscores():
    pdf = f"{H}/storage/pdf-files/documents/Revised%20Budget-2022-23-2.pdf"
    assert ev.tolerant_key(pdf) == ev.tolerant_key(f"{H}/storage/pdf-files/documents/Revised Budget-2022-23-2.pdf")
    assert ev.tolerant_key(pdf) != ev.tolerant_key(pdf.lower())
    assert ev.tolerant_key(f"{H}/files/a_b.pdf") != ev.tolerant_key(f"{H}/files/a-b.pdf")


def test_a_path_with_no_page_number_is_not_folded():
    assert ev.tolerant_key(f"{H}/About_Us") != ev.tolerant_key(f"{H}/about-us")
    assert ev.tolerant_key(f"{H}/About_Us") == ev.tolerant_key(f"{H}/About_Us/")


def test_the_risk_example_bare_and_en_count_as_one_page():
    # On these sites the bare address is often the Kannada page: the key cannot tell them apart. Documented risk.
    assert ev.tolerant_key(f"{H}/41/rules") == ev.tolerant_key(f"{H}/41/rules/en")


# -- the Eval page's citation comparison -----------------------------------------------------------------------------
TEAM = [
    {"city": "City", "parastatal": "AAA", "question": "UPD 1a", "section": "UPD", "split": "dev", "human_score": 5.0,
     "human_sources": ["https://x.gov.in/160/Right%20to%20information/en", "https://x.gov.in/files/Budget%20Plan.pdf",
                       "https://x.gov.in/lost"]},
]  # fmt: skip


def test_the_slug_tolerant_state_is_separate_and_the_exact_headline_does_not_move():
    cits = [
        _source("AAA-01", "https://x.gov.in/160/right-to-information"),
        _source("AAA-02", "https://x.gov.in/files/Budget Plan.pdf"),
    ]
    plain = ev.citations_section(TEAM, rd_with([]))["headline"]
    out = ev.citations_section(TEAM, rd_with(cits))
    h = out["headline"]
    # exact: unchanged. The PDF is already covered by the old same-document rule; the page is not covered exactly.
    assert h["with_team"] == 1 and h["counts_with_team"][ev.SAME] == 0 and h["counts_with_team"][ev.DOC] == 1
    assert h["slug_with_team"] == 1 and h["with_team_incl_slug"] == 2 and h["ai_alone_incl_slug"] == 2
    assert h["links"] == 3 and set(plain["counts_with_team"]) == set(h["counts_with_team"])
    by_link = {r["Human link"]: r for r in out["table"]}
    first = by_link["https://x.gov.in/160/Right%20to%20information/en"]
    assert first["With the team's links"] == ev.NOT_FOUND and first["Slug tolerant"] == ev.SLUG
    assert first["Citation ID (slug tolerant)"] == "AAA-01"
    assert by_link["https://x.gov.in/lost"]["Slug tolerant"] == ""
    agency = out["by_agency"][0]
    assert agency["Covered, with the team's links"] == 1 and agency["Covered incl. slug tolerant"] == 2


def test_an_exact_match_is_not_counted_again_as_slug_tolerant():
    out = ev.citations_section(ROWS, rd_with([_source("AAA-01", "https://x.gov.in/a")]))
    h = out["headline"]
    assert h["slug_with_team"] == 0 and h["with_team_incl_slug"] == h["with_team"] == 1


def test_an_unusable_row_is_never_a_slug_tolerant_match():
    out = ev.citations_section(TEAM, rd_with([_source("AAA-01", "https://x.gov.in/160/right-to-information", verified=False)]))
    assert out["headline"]["slug_with_team"] == 0


def test_the_headline_lines_show_both_numbers():
    import eval_page

    cits = [_source("AAA-01", "https://x.gov.in/160/right-to-information")]
    lines = dict(eval_page._head_citations(ev.citations_section(TEAM, rd_with(cits))))
    assert lines["Human citations covered, with the team's links"].startswith("0 of 3")  # no PDF row here
    assert lines["Human citations covered, with the team's links, including slug-tolerant"].startswith("1 of 3")
    assert lines["Human citations covered, by the AI alone, including slug-tolerant"].startswith("1 of 3")


# -- the link replay scorer ------------------------------------------------------------------------------------------
def _site():
    specs = [("https://x.gov.in/", "home", 0), ("https://x.gov.in/160/right-to-information/en", "RTI", 1),
             ("https://x.gov.in/files/Budget Plan.pdf", "Budget", 1), ("https://x.gov.in/gone-page", "Other", 1)]  # fmt: skip
    return lr.SiteLinks("AAA", "map", [lr.LinkRow(i, u, a, d) for i, (u, a, d) in enumerate(specs)])


def _golden(url, cits, site, status=None):
    index = {evl.normalise_url(r.url): r for r in site.links}
    tindex = {ev.tolerant_key(r.url): r for r in site.links}
    return evl.golden_for_link("AAA", url, evl.normalise_url(url), ["UPD 1a"], cits, status or {}, index, tindex)


def test_a_team_link_found_in_the_map_only_by_the_tolerant_key_is_kept_apart():
    site = _site()
    g = _golden("https://x.gov.in/160/Right%20to%20information/en", [], site)
    assert g.link_id is None and g.tolerant_id == 1 and not g.slug_found
    pdf = _golden("https://x.gov.in/files/Budget%20Plan.pdf", [], site)
    assert pdf.link_id is None and pdf.tolerant_id == 2
    exact = _golden("https://x.gov.in/gone-page", [], site)
    assert exact.link_id == 3 and exact.tolerant_id is None


def test_a_team_link_found_in_the_sheet_only_by_the_tolerant_key_keeps_its_exact_state():
    site = _site()
    g = _golden("https://x.gov.in/160/Right%20to%20information/en", [_source("AAA-01", "https://x.gov.in/160/right-to-information")], site)
    assert g.state == evl.NOT_SEEN and g.slug_found  # the exact state is untouched; the tolerant flag is separate
    row = evl.coverage_table([evl.AgencyScore("AAA", [g])])[0]
    assert row["Found by the app"] == 0 and row["Found, slug tolerant"] == 1 and row["Found incl. slug-tolerant"] == 1
    assert row["In the links used"] == 0 and row["In the links used, slug tolerant"] == 1
    assert row["In the links used incl. slug-tolerant"] == 1
