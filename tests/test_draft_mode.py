"""Draft mode: the setting, the confidence rules, the local search and Step 2 with the gates as reducers.
A scripted model answers; no network, no real model. Strict mode stays as the earlier tests describe it."""
# ruff: noqa: F811  (the fixtures imported from test_step2_zero_gate are used by name)

import dataclasses
import json

import pytest

from asics_agent import draft_mode as dm
from asics_agent.agents.sections.base import build_section_agent
from asics_agent.categories import _answer_mode, category_settings
from asics_agent.config import get_settings
from asics_agent.crawl.index import Document, open_index
from asics_agent.models import RunContext
from asics_agent.services import Services
from tests.test_step2_zero_gate import (  # noqa: F401  (fixtures)
    FULL,
    ZERO,
    Scripted,
    agency,
    bank,
    make_source,
)

F = dm.Facts


# -- item 1: the setting -----------------------------------------------------------------------------------
def test_the_setting_defaults_to_strict_and_reads_draft():
    assert _answer_mode(None) == "strict" and _answer_mode("") == "strict"
    assert _answer_mode("draft") == "draft" and _answer_mode(" Draft ") == "draft"
    assert _answer_mode("loose") == "strict"  # anything else is strict


def test_the_parastatal_file_sets_draft_and_the_environment_can_override(monkeypatch):
    from asics_agent.categories import load_categories

    found, _ = load_categories(get_settings().agent_setup_dir)
    assert found["parastatal"].answer_mode == "draft"
    assert found["ulg"].answer_mode == "strict"  # a category that does not say so
    monkeypatch.setenv("ASICS_ANSWER_MODE", "draft")
    assert category_settings(get_settings(), "parastatal").answer_mode == "draft"
    monkeypatch.setenv("ASICS_ANSWER_MODE", "strict")
    assert category_settings(get_settings(), "parastatal").answer_mode == "strict"
    assert dm.is_draft(dataclasses.replace(get_settings(), answer_mode="draft"))
    assert not dm.is_draft(get_settings())  # the test session runs strict


# -- item 2: the confidence rules ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "facts, level",
    [
        # (a) positive evidence, answered
        (F(2.5, answered=True, quote_found=True), dm.HIGH),
        (F(2.5, answered=True, quote_found=True, zero_state="allowed"), dm.HIGH),
        (F(2.5, answered=True, quote_found=True, zero_state="missing"), dm.MEDIUM),
        (F(2.5, answered=True, quote_found=True, zero_state="unreadable"), dm.MEDIUM),
        (F(2.5, answered=True, quote_found=False), dm.MEDIUM),
        (
            F(2.5, answered=True, quote_found=True, archived=True),
            dm.MEDIUM,
        ),  # never High on an archived copy
        (
            F(2.5, answered=True, quote_found=True, capped=True),
            dm.MEDIUM,
        ),  # an undated Law/Policy source
        (
            F(2.5, answered=True, quote_found=True, model=dm.NEEDS),
            dm.NEEDS,
        ),  # the model can only lower
        (F(2.5, answered=True, quote_found=True, model=dm.MEDIUM), dm.MEDIUM),
        # (c) partial evidence
        (F(2.5, answered=False, quote_found=True), dm.NEEDS),
        (F(None), dm.NEEDS),  # no draft score
        # (b) a zero for absence
        (F(0.0, zero_kind="absence", zero_state="allowed", crawl="complete"), dm.MEDIUM),
        (F(0.0, zero_kind="mixed", zero_state="allowed", crawl="complete"), dm.MEDIUM),
        (F(0.0, zero_kind="absence", zero_state="allowed", crawl="incomplete"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="allowed", crawl="none"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="allowed", crawl="gaps"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="missing", crawl="complete"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="unreadable", crawl="complete"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="blocked_by_scan", crawl="complete"), dm.NEEDS),
        (F(0.0, zero_kind="absence", zero_state="allowed", crawl="complete", own_hits=1), dm.NEEDS),
        (
            F(0.0, zero_kind="absence", zero_state="allowed", crawl="complete", archived=True),
            dm.NEEDS,
        ),
        (F(0.0, zero_kind="condition", zero_state="allowed", crawl="complete"), dm.NEEDS),
        (
            F(0.0, zero_kind="absence", zero_state="allowed", crawl="complete", capped=True),
            dm.MEDIUM,
        ),
    ],
)
def test_the_confidence_rules(facts, level):
    assert dm.confidence(facts)[0] == level


def test_a_zero_is_never_high_and_every_level_has_a_reason():
    for kind in ("absence", "mixed", "condition", "none"):
        for state in ("allowed", "missing", "unreadable", "blocked_by_scan", "no_rule", ""):
            for crawl in ("complete", "incomplete", "none", "gaps"):
                level, why = dm.confidence(
                    F(
                        0.0,
                        answered=True,
                        quote_found=True,
                        zero_kind=kind,
                        zero_state=state,
                        crawl=crawl,
                        model=dm.HIGH,
                    )
                )
                assert level != dm.HIGH and why


def test_the_models_words_are_mapped_and_unknown_words_ignored():
    assert dm.model_level("High") == dm.HIGH and dm.model_level("low") == dm.NEEDS
    assert dm.model_level("Needs  confirmation") == dm.NEEDS and dm.model_level("Very high") == ""
    assert dm.tighter(dm.HIGH, dm.MEDIUM) == dm.MEDIUM and dm.tighter("", dm.HIGH) == dm.HIGH


def test_the_labels_say_in_plain_words_what_each_level_means():
    assert dm.LABELS == {
        "High": "High = sure",
        "Medium": "Medium = probably",
        "Needs confirmation": "Needs confirmation = please check",
    }


def test_priority_puts_partial_evidence_first_and_zeros_last():
    assert dm.priority(dm.HIGH, 5.0) is None
    assert dm.priority(dm.NEEDS, 2.5, "partial evidence") == 1
    assert dm.priority(dm.NEEDS, None, "no draft score") == 1
    assert dm.priority(dm.MEDIUM, 2.5) == 2
    assert (
        dm.priority(dm.NEEDS, 0.0, "zero not fully supported: 2 relevant own-site passage(s) found")
        == 2
    )
    assert dm.priority(dm.NEEDS, 0.0, "zero not fully supported: a required source is missing") == 3
    assert dm.priority(dm.MEDIUM, 0.0) == 4
    assert dm.in_review_queue(dm.NEEDS, 2.5) and dm.in_review_queue(dm.MEDIUM, 0.0)
    assert not dm.in_review_queue(dm.MEDIUM, 2.5) and not dm.in_review_queue(dm.HIGH, 5.0)


def test_what_i_checked_names_the_sources_the_search_the_crawl_and_the_gaps():
    search = dm.SearchResult(
        terms="plan consult", passages=[1, 2], own_checked=7, own_hits=0, available=True
    )
    text = dm.what_i_checked(
        sources_read=["A-01", "A-02"],
        search=search,
        crawl="incomplete",
        missing=["Rules"],
        unreadable=["A-03"],
        archived=["A-04 (ARCHIVED)"],
        basis="b",
    )
    for part in (
        "A-01, A-02",
        "“plan consult”",
        "7 own-site passages",
        "Site crawl: incomplete",
        "Missing: Rules",
        "Did not open: A-03",
        "ARCHIVED",
    ):
        assert part in text
    assert "no index available" in dm.what_i_checked(search=dm.SearchResult())


# -- item 3: the local search --------------------------------------------------------------------------------
@pytest.fixture
def index(tmp_path):
    idx = open_index(tmp_path)
    own = "The Board shall prepare its plan in consultation with the municipal corporation and the ULG."
    far = "The annual report lists tenders and recruitment. Nothing else here."
    idx.add(
        Document(
            url="https://site.gov.in/a",
            text=own,
            agency="AAA",
            city="Sample City",
            state="S",
            origin="own_site",
            copy_type="plain HTTP",
        )
    )
    idx.add(
        Document(
            url="https://site.gov.in/b",
            text=far,
            agency="AAA",
            city="Sample City",
            state="S",
            origin="own_site",
        )
    )
    idx.add(
        Document(
            url="https://law.gov.in/c",
            text=own,
            agency="AAA",
            city="Sample City",
            state="S",
            origin="citation_sheet",
            copy_type="ARCHIVED 2026-05-01",
        )
    )
    idx.add(
        Document(
            url="https://other.gov.in/d",
            text=own,
            agency="ZZZ",
            city="Other City",
            state="S",
            origin="own_site",
        )
    )
    idx.close()
    return tmp_path


def _req(code="UPD 1a"):
    from asics_agent import source_requirements as sr

    return sr.required_for(code)


def test_the_search_finds_own_site_passages_and_counts_the_relevant_ones(index):
    found = dm.local_search(index, city="Sample City", agency="AAA", req=_req("UPD 1b"))
    assert (
        found.available and found.own_checked == 1
    )  # the passage that shares no term is not returned
    assert found.own_hits == 1  # only the page that matches every scan pattern of the register row
    assert {p.url for p in found.passages} >= {"https://site.gov.in/a", "https://law.gov.in/c"}
    assert all(
        "Other City" != p.city for p in found.passages
    )  # another city's agency is never searched
    assert found.all_hits >= 1


def test_the_block_for_the_model_shows_url_copy_mark_and_origin_and_says_it_is_a_lead(index):
    found = dm.local_search(index, city="Sample City", agency="AAA", req=_req("UPD 1b"))
    block = dm.search_block(found)
    assert "https://site.gov.in/a" in block and "own_site" in block and "plain HTTP" in block
    assert "ARCHIVED 2026-05-01" in block and "citation_sheet" in block
    assert "not sources" in block and "word-for-word quote" in block
    assert dm.search_block(dm.SearchResult()) == ""


def test_no_index_or_no_terms_gives_an_empty_unavailable_result(tmp_path):
    none = dm.local_search(tmp_path, city="C", agency="AAA", req=_req())
    assert not none.available and none.own_hits == 0 and none.passages == []


def test_a_question_without_scan_patterns_has_no_relevant_hit(index):
    assert not dm.is_relevant("anything", [])
    assert dm.is_relevant("plan and consult", ["plan", "consult"])


# -- Step 2 in draft mode ------------------------------------------------------------------------------------
@pytest.fixture
def ask_draft(tmp_path, bank, agency):  # noqa: F811
    def run(code, reply, sources, *, mode="draft", index_root=None, citation_all=None):
        settings = dataclasses.replace(
            category_settings(get_settings(), "parastatal"),
            outputs_dir=index_root or tmp_path,
            outputs_root=index_root or tmp_path,
            required_sources=True,
            human_verified_sources=True,
            scale_levels_questions=(),
            answer_mode=mode,
        )
        llm = Scripted(reply=reply)
        llm.sent.clear()
        services = Services(llm=llm, http=None, settings=settings)
        task = {
            "run": RunContext(
                run_id="r1",
                city="sample",
                city_name="Sample City",
                state_name="S",
                ulg="Sample City Municipal Corporation",
                workspace=str(tmp_path),
                output_dir=str(tmp_path),
                cache_dir=str(tmp_path),
            ),
            "parastatal": agency,
            "question": bank[code],
            "citation_sources": [s for s in sources if s.verification_status == "Verified"],
            "citation_all": citation_all or sources,
        }
        out = build_section_agent(bank[code].pillar, services).invoke(task)
        message = next((m for m in llm.sent if "Question " in m), "")  # "" when the model was not asked
        return out["answers"][0], message

    return run


def test_strict_mode_is_unchanged_and_writes_no_draft_columns(ask_draft, make_source):  # noqa: F811
    answer, _ = ask_draft("UPD 1a", ZERO, [make_source("ACT"), make_source("RULES")], mode="strict")
    assert answer.proposed_score is None and answer.status == "Insufficient Evidence"
    assert (
        answer.what_i_checked == ""
        and answer.review_priority is None
        and answer.confidence == "High"
    )


def test_draft_mode_keeps_the_zero_a_missing_source_used_to_drop_and_lowers_the_confidence(
    ask_draft, make_source
):  # noqa: F811
    answer, message = ask_draft(
        "UPD 1a", ZERO, [make_source("ACT"), make_source("RULES")]
    )  # T&CP Act missing
    assert answer.proposed_score == 0
    assert answer.confidence == dm.NEEDS and answer.review_priority == 3
    assert "a required source is missing" in answer.review_reason
    assert "Missing: Town and Country Planning Act [TCP]" in answer.what_i_checked
    assert "DRAFT MODE" in message and "do not leave the score blank" in message.lower().replace(
        "not leave", "not leave"
    )
    assert "DRAFT ZERO" in answer.notes
    assert answer.blank_reason == ""  # not blank


def test_draft_mode_zero_with_every_source_present_still_needs_a_complete_crawl_for_medium(
    ask_draft, make_source
):  # noqa: F811
    answer, _ = ask_draft("UPD 1a", ZERO, FULL(make_source))
    assert answer.proposed_score == 0 and answer.status == "Answered — Verified Source"
    assert answer.confidence == dm.NEEDS  # no complete crawl in this made-up agency
    assert "Site crawl: none" in answer.what_i_checked and "site crawl none" in answer.review_reason


def test_draft_mode_a_source_that_did_not_open_is_a_flag_not_a_hold(ask_draft, make_source):  # noqa: F811
    sources = [make_source("ACT", verified=False), make_source("RULES"), make_source("TCP")]
    answer, _ = ask_draft("UPD 1a", ZERO, sources)
    assert answer.status != "Human Verification Required" and answer.proposed_score == 0
    assert answer.confidence == dm.NEEDS and "Did not open" in answer.what_i_checked


def test_draft_mode_when_the_scan_found_text_the_models_zero_is_kept_as_a_draft_for_review(
    ask_draft, make_source
):  # noqa: F811
    deep = (
        "\n\n".join(f"Section {i}. Nothing." for i in range(300))
        + "\n\nSection 301. The Board shall prepare its plan in consultation with the municipal corporation."
    )
    answer, message = ask_draft(
        "UPD 1a", ZERO, [make_source("ACT", deep), make_source("RULES"), make_source("TCP")]
    )
    assert (
        answer.proposed_score == 0 and answer.confidence == dm.NEEDS and answer.review_priority == 2
    )
    assert "SCAN FOUND" in message and "best-supported score" in message


def test_draft_mode_a_positive_score_still_needs_a_quote_that_exists(ask_draft, make_source):  # noqa: F811
    text = "Section 16. The Board shall prepare its plan in consultation with the Corporation."
    good = {
        "sufficiency": "sufficient",
        "answer": "Consultation is mandatory.",
        "proposed_score": 2.5,
        "citation_id": "AAA-01",
        "evidence_excerpt": "The Board shall prepare its plan in consultation with the Corporation",
        "notes": "CLASS: A1; CONFIDENCE: High; BAND: 2.5",
    }
    sources = [make_source("ACT", text), make_source("RULES"), make_source("TCP")]
    answer, _ = ask_draft("UPD 1a", good, sources)
    assert answer.proposed_score == 2.5 and answer.confidence in (dm.HIGH, dm.MEDIUM)
    bad = {**good, "evidence_excerpt": "The Board may ignore every plan"}
    answer, _ = ask_draft("UPD 1a", bad, sources)
    assert (
        answer.status == "Human Verification Required" and answer.proposed_score is None
    )  # no quote, no score


def test_draft_mode_positive_with_a_missing_source_is_medium_and_a_partial_one_needs_confirmation(
    ask_draft, make_source
):  # noqa: F811
    text = "Section 16. The Board shall prepare its plan in consultation with the Corporation."
    full = {
        "sufficiency": "sufficient",
        "answer": "x",
        "proposed_score": 2.5,
        "citation_id": "AAA-01",
        "evidence_excerpt": "The Board shall prepare its plan in consultation with the Corporation",
        "notes": "CLASS: A1; CONFIDENCE: High; BAND: 2.5",
    }
    only_act = [make_source("ACT", text)]  # Rules and T&CP missing
    answer, _ = ask_draft("UPD 1a", full, only_act)
    assert (
        answer.proposed_score == 2.5
        and answer.confidence == dm.MEDIUM
        and answer.review_priority == 2
    )
    answer, _ = ask_draft("UPD 1a", {**full, "sufficiency": "partial"}, only_act)
    assert (
        answer.status == "Partially Answered"
        and answer.confidence == dm.NEEDS
        and answer.review_priority == 1
    )


def test_draft_mode_an_archived_copy_never_gives_a_high_score_or_a_medium_zero(
    ask_draft, make_source
):  # noqa: F811
    text = "Section 16. The Board shall prepare its plan in consultation with the Corporation."
    act = make_source("ACT", text)
    act.copy_type = "ARCHIVED 2026-05-01"
    reply = {
        "sufficiency": "sufficient",
        "answer": "x",
        "proposed_score": 2.5,
        "citation_id": "AAA-01",
        "evidence_excerpt": "The Board shall prepare its plan in consultation with the Corporation",
        "notes": "CLASS: A1; CONFIDENCE: High; BAND: 2.5",
    }
    answer, _ = ask_draft("UPD 1a", reply, [act, make_source("RULES"), make_source("TCP")])
    assert answer.proposed_score == 2.5 and answer.confidence == dm.MEDIUM
    assert "Archived or partial copies" in answer.what_i_checked


def test_draft_mode_the_models_empty_reply_becomes_a_draft_zero_only_when_the_methodology_defines_absence(
    ask_draft, make_source
):  # noqa: F811
    nothing = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    answer, _ = ask_draft("UPD 1a", nothing, FULL(make_source))
    assert (
        answer.proposed_score == 0
        and answer.confidence == dm.NEEDS
        and answer.review_priority is not None
    )
    assert (
        answer.status == "Insufficient Evidence"
    )  # the status stays honest; the draft zero carries a confidence


def test_draft_mode_a_question_with_no_zero_condition_stays_blank_for_a_person(
    ask_draft, make_source, bank
):  # noqa: F811
    from asics_agent import source_requirements as sr

    none_codes = [
        c for c in bank if (r := sr.required_for(c)) is not None and r.zero_kind == "none"
    ]
    assert none_codes, "the register has questions with no zero condition"
    code = none_codes[0]
    nothing = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    answer, message = ask_draft(code, nothing, [make_source("ACT")])
    assert answer.proposed_score is None
    assert "No zero condition" in answer.review_reason


def test_the_search_block_reaches_the_model_in_draft_mode_only(ask_draft, make_source, tmp_path):  # noqa: F811
    idx = open_index(tmp_path)
    idx.add(
        Document(
            url="https://site.gov.in/a",
            text="The parastatal is required to coordinate its planning with the municipal corporation and to consult it.",
            agency="AAA",
            city="Sample City",
            state="S",
            origin="own_site",
        )
    )
    idx.close()
    _, draft_message = ask_draft("UPD 1a", ZERO, FULL(make_source), index_root=tmp_path)
    assert "LOCAL SEARCH" in draft_message and "https://site.gov.in/a" in draft_message
    _, strict_message = ask_draft(
        "UPD 1a", ZERO, FULL(make_source), mode="strict", index_root=tmp_path
    )
    assert "LOCAL SEARCH" not in strict_message


def test_a_relevant_own_site_passage_stops_the_fallback_zero(ask_draft, make_source, tmp_path):  # noqa: F811
    idx = open_index(tmp_path)
    idx.add(
        Document(
            url="https://site.gov.in/a",
            text="The parastatal is required to coordinate its planning with the municipal corporation and to consult it.",
            agency="AAA",
            city="Sample City",
            state="S",
            origin="own_site",
        )
    )
    idx.close()
    nothing = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    answer, _ = ask_draft("UPD 1a", nothing, FULL(make_source), index_root=tmp_path)
    assert (
        answer.proposed_score is None
    )  # relevant text exists: the evidence is doubtful, no draft score
    assert answer.confidence == dm.NEEDS and answer.review_priority == 1
    assert "1 relevant" in answer.what_i_checked


def test_json_is_still_what_the_model_returns():
    assert json.loads(json.dumps(ZERO))["zero_checked"] is True


def test_a_roll_up_is_as_sure_as_its_least_sure_part_and_is_not_queued_itself():
    from asics_agent.agents.rollup import compute_rollups
    from asics_agent.models import Answer, Question

    mq = Question(
        id="UPD 1",
        raw_id="UPD 1",
        row=1,
        pillar="UPD",
        pillar_name="UPD",
        text="t",
        tag="MQ",
        max_score=10,
        methodology="Sum of the sub-questions",
        children=["UPD 1a", "UPD 1b"],
    )
    kids = {
        c: Question(
            id=c,
            raw_id=c,
            row=2,
            pillar="UPD",
            pillar_name="UPD",
            text="t",
            tag="SQ",
            max_score=5,
            parent_id="UPD 1",
        )
        for c in mq.children
    }
    qs = {"UPD 1": mq, **kids}
    applicable = {"AAA": ["UPD 1", "UPD 1a", "UPD 1b"]}
    both = [
        Answer(
            parastatal_id="AAA",
            question_id="UPD 1a",
            proposed_score=5,
            confidence=dm.HIGH,
            what_i_checked="x",
        ),
        Answer(
            parastatal_id="AAA",
            question_id="UPD 1b",
            proposed_score=0,
            confidence=dm.NEEDS,
            what_i_checked="y",
        ),
    ]
    roll = compute_rollups(qs, applicable, both)[0]
    assert roll.proposed_score == 5 and roll.confidence == dm.NEEDS and roll.review_priority is None
    one = compute_rollups(qs, applicable, both[:1])[0]
    assert one.status == "Partially Answered" and one.confidence == dm.NEEDS  # a part has no score
    strict = [
        Answer(parastatal_id="AAA", question_id=c, proposed_score=5, confidence="High")
        for c in mq.children
    ]
    assert (
        compute_rollups(qs, applicable, strict)[0].confidence == ""
    )  # a strict-mode roll-up is unchanged


def test_the_draft_rules_name_no_city_agency_or_question():
    """The rules read only the register, the settings and the data, so a new city needs no code change."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "asics_agent"
    names = re.compile(
        r"Bengaluru|Bangalore|Bhubaneswar|Surat|Lucknow|BWSSB|BMTC|\bBDA\b|WATCO|CRUT|BMRCL|KRIDE",
        re.I,
    )
    codes = re.compile(r"\b(?:UPD|DPG|SC) \d+[a-z]?\b")
    for name in ("draft_mode.py", "review_queue.py", "draft_eval.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert not names.search(text), f"{name} names a city or an agency"
        # SC 2, 12a and 12b are the questions the benchmark rule names; they are the only codes allowed, and not here
        assert not codes.search(text), f"{name} names a question"


def test_a_made_up_city_runs_in_draft_mode_without_any_code_change(run_steps, services):
    import dataclasses

    services.settings = dataclasses.replace(services.settings, answer_mode="draft")
    run_steps("sources")
    answers = run_steps("answers")["answers"]
    assert answers and all(a.confidence in ("", *dm.LEVELS) for a in answers)
    assert any(a.what_i_checked for a in answers)


def test_a_model_that_leaves_the_score_blank_for_the_reviewer_is_not_overruled_by_a_fallback_zero(
    ask_draft, make_source
):
    """The model wrote SCORE-BLANK: the row stays blank, Needs confirmation, Review Priority 1."""
    blank = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A2; CONFIDENCE: Needs confirmation; BAND: Part A ?. SCORE-BLANK: only the crawl is "
        "missing, so I leave the score blank for the reviewer to decide whether 0 applies.",
    }
    answer, _ = ask_draft("UPD 1a", blank, FULL(make_source))
    assert answer.proposed_score is None
    assert answer.confidence == dm.NEEDS and answer.review_priority == 1
    assert "DRAFT ZERO" not in answer.notes
    assert dm.model_left_blank("x SCORE-BLANK: y") and not dm.model_left_blank("CLASS: A1; BAND: 0")
    from asics_agent import review_queue as rq

    queued = rq.from_answers([answer], {"UPD 1a": _bank_q()}, [], "Sample City")
    assert [(r.code, r.priority, r.draft) for r in queued] == [("UPD 1a", 1, None)]


def _bank_q():
    from asics_agent.models import Question

    return Question(
        id="UPD 1a",
        raw_id="UPD 1a",
        row=1,
        pillar="UPD",
        pillar_name="UPD",
        text="t",
        tag="SQ",
        max_score=5,
    )
