"""Cleaning, token counting, windows and questions for a decision call: pure code, no network."""

import pytest

from asics_agent import decision_text as dt
from asics_agent.crawl.decide import QuestionInfo

MENU = ["Government of Karnataka", "Skip to main content", "Search this website", "Screen Reader", "Colour Contrast",
        "[https://x.example/rti] RTI", "[https://x.example/tenders] Tenders", "Login", "Feedback", "Back"]
NOTICE = "Last date for submission of the annual tender documents is 30 December 2026 at 5 pm sharp"


def site(n=30, notice=False, kn=False):
    pages = {}
    for i in range(n):
        body = f"Own content of page {i}: the board met on day {i} and approved the budget item {i * 7}."
        lines = [f"SOURCE URL: https://x.example/p{i}", "", *MENU, body]
        if notice:
            lines.append(NOTICE)
        pages[f"p{i}"] = "\n".join(lines) + "\n"
    return pages


def test_tokens_are_estimated_from_characters_and_kannada_counts_more():
    assert dt.estimate_tokens("a" * 400) == pytest.approx(101, abs=2)
    assert dt.estimate_tokens("ಕ" * 150) == pytest.approx(101, abs=2)  # 150 / 1.5
    assert dt.kannada_share("ಕನ್ನಡ abc") > 0.5 and dt.kannada_share("english only") == 0


def test_the_input_budget_leaves_room_for_the_questions():
    assert dt.input_budget(16_000) == 262_144 - 16_000 - 2000
    assert dt.input_budget(10**9) == 0


def test_menu_lines_are_taken_out_but_the_page_own_text_is_kept():
    texts = site()
    r = dt.clean_pages(texts)
    assert r.cleaned_groups == {"other": 30}
    for key, t in r.texts.items():
        assert f"Own content of page {key[1:]}" in t
        assert t.startswith("SOURCE URL:")
    assert r.chars_after() < 0.5 * r.chars_before(texts)
    assert "Screen Reader" in r.texts["p0"]  # the first page keeps every repeated line once
    assert "Screen Reader" not in r.texts["p5"] and "Screen Reader" in r.removed["p5"]


def test_a_repeated_notice_is_kept_on_the_first_page_and_listed_for_a_person():
    r = dt.clean_pages(site(notice=True))
    assert NOTICE in r.texts["p0"]
    assert NOTICE not in r.texts["p9"]  # lost from the other pages: the documented cost
    assert [(ln, n, k) for ln, n, k in r.notice_like] == [(NOTICE, 30, "p0")]


def test_a_menu_link_list_is_not_taken_for_a_notice():
    line = "[https://a.example/1] Tender 2026 [https://a.example/2] Notice 2025 [https://a.example/3] Circular 12 of the board and RTI Acts"
    assert not dt._protected(line)
    assert dt._protected(NOTICE)


def test_a_small_group_is_not_cleaned():
    texts = site(n=10)
    r = dt.clean_pages(texts)
    assert r.skipped_groups == {"other": 10} and r.texts == texts and not any(r.removed.values())


def test_the_two_languages_are_counted_apart():
    en, kn = site(25), {f"k{i}": t.replace("Own content", "ಕನ್ನಡ ವಿಷಯ " * 12) for i, t in enumerate(site(25).values())}
    r = dt.clean_pages({**en, **kn})
    assert r.cleaned_groups == {"kn": 25, "other": 25}


def test_a_line_that_sits_on_few_pages_is_not_a_menu_line():
    texts = site()
    for i in range(3):
        texts[f"p{i}"] += "A footnote on three pages only.\n"
    r = dt.clean_pages(texts)
    assert all("A footnote on three pages only." in r.texts[f"p{i}"] for i in range(3))


def test_a_text_that_fits_is_one_window():
    w = dt.split_windows("short text\nsecond line", 1000)
    assert w.parts == ["short text\nsecond line"] and not w.cut


def test_a_long_text_is_cut_at_line_ends_with_an_overlap():
    text = "\n".join(f"line {i} " + "word " * 20 for i in range(400))
    w = dt.split_windows(text, 1000, overlap_tokens=100, max_windows=20)
    assert len(w.parts) > 1 and not w.cut
    assert all(dt.estimate_tokens(p) <= 1000 for p in w.parts)
    a, b = w.parts[0].splitlines(), w.parts[1].splitlines()
    assert a[-1] in b[:6]  # the overlap
    assert all(f"line {i} " in text for i in (0, 399)) and "line 399" in w.parts[-1]


def test_more_windows_than_allowed_are_not_made_and_the_rest_is_counted():
    text = "\n".join(f"line {i} " + "word " * 20 for i in range(800))
    w = dt.split_windows(text, 1000, overlap_tokens=100, max_windows=2)
    assert len(w.parts) == 2 and w.cut and w.dropped_tokens > 0


def test_one_huge_line_is_cut_by_characters_and_never_loops_forever():
    w = dt.split_windows("x" * 40_000, 1000, max_windows=50)
    assert len(w.parts) >= 10 and all(dt.estimate_tokens(p) <= 1000 + 2 for p in w.parts)


def test_a_window_smaller_than_the_floor_is_refused():
    with pytest.raises(ValueError):
        dt.split_windows("x", 10)


def q(code="UPD 3a"):
    return QuestionInfo(code, "Is the budget published?", "Score 1 if the budget is on the website. " * 10, "Annual budget", "Check the PDF")


def test_a_question_is_written_with_or_without_the_methodology():
    full, lean = dt.question_instructions(q()), dt.question_instructions(q(), lean=True)
    assert "How it is scored" in full and "How it is scored" not in lean
    assert "Annual budget" in lean and "Check the PDF" in lean and "UPD 3a" in lean
    assert len(lean) < len(full)


def test_the_payload_has_safe_keys_and_a_token_estimate_and_lean_is_smaller():
    qs = [q("UPD 3a"), q("SC 6b")]
    full, lean = dt.question_payload(qs), dt.question_payload(qs, lean=True)
    assert set(full.questions) == {"UPD_3a", "SC_6b"} and full.codes == {"UPD_3a": "UPD 3a", "SC_6b": "SC 6b"}
    assert all(v["type"] == "noul" for v in full.questions.values())
    assert 0 < lean.tokens < full.tokens


def test_the_input_ends_with_a_newline_and_names_the_page():
    s = dt.build_input("body text\n\n", title="Budget 2026")
    assert s.endswith("body text\n") and "PAGE TITLE: Budget 2026" in s and "ONE page" in s


def test_the_decision_crawl_caps_are_settings_with_the_first_test_values():
    from asics_agent.categories import category_settings
    from asics_agent.config import get_settings

    s = get_settings()
    assert (s.site_crawl_parent_pages, s.site_crawl_doc_pages) == (800, 100)
    c = category_settings(s, "parastatal")
    assert (c.site_crawl_parent_pages, c.site_crawl_doc_pages) == (800, 100)
