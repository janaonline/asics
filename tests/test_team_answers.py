"""The programme team's five answers, the reason codes for blank scores, the consistency checks, the
missing-required-source policy and the eval's per-row columns (Dec 2026). Offline: no model, no network."""

import collections
import dataclasses
import re
import tempfile
from pathlib import Path

import pytest

from asics_agent import bank_builder as bb
from asics_agent import reason_codes as rc
from asics_agent import source_requirements as sr
from asics_agent.agents.final_qa import citations_used, qa_answers, score_consistency
from asics_agent.categories import category_settings, load_bank
from asics_agent.config import PROJECT_ROOT, get_settings
from asics_agent.models import Answer, Parastatal, Source
from asics_agent.parastatal_types import canonical_type, type_label
from asics_agent.question_bank import load_question_bank
from asics_agent.scoring import compare as cmp
from asics_agent.scoring.ai import REASONS
from asics_agent.scoring.score_levels import scale_for, score_levels
from asics_agent.scoring.skeleton import check_questions
from asics_agent.scoring.template_scoring import NOT_SCORED_REASONS
from asics_agent.scoring.tolerance import SUM_TOLERANCE, close


@pytest.fixture(scope="module")
def settings():
    return category_settings(get_settings(), "parastatal")


@pytest.fixture(scope="module")
def bank(settings):
    return load_bank(settings)[0]


# -- 3. one tolerance ----------------------------------------------------------------------------------
def test_the_tolerance_treats_9_99_as_10_and_not_9_9():
    assert SUM_TOLERANCE == 0.02
    assert close(9.99, 10) and close(10, 9.99) and close(3.33 * 3, 10)
    assert not close(9.9, 10) and not close(5, 5.03)


def test_the_bank_has_no_sum_problem_for_dpg_7(bank):
    problems = check_questions(bank)
    assert not [p for p in problems if p.startswith("DPG 7 ") and "add up" in p]


# -- 1. scale for DPG 4a to 4e only --------------------------------------------------------------------
def test_scale_is_on_for_dpg_4a_to_4e_and_nothing_else(settings, bank):
    for code in ("DPG 4a", "DPG 4b", "DPG 4c", "DPG 4d", "DPG 4e"):
        assert scale_for(settings, code) is True
        q = bank[code]
        assert q.max_score == 2
        rule = score_levels(q.methodology, q.max_score, scale_for(settings, code), code)
        assert rule.kind == "levels" and set(rule.levels) == {2, 1, 0}
        assert rule.allows(2) and rule.allows(1) and rule.allows(0) and not rule.allows(5)
    assert not scale_for(settings, "UPD 1a") and not scale_for(settings, "DPG 5a")


def test_a_mismatch_elsewhere_is_still_left_for_a_person(settings):
    text = "10 — a\n2.5 — b\n0 — c"
    other = score_levels(text, 5, scale_for(settings, "SC 12a"), "SC 12a")
    assert other.mismatch and not other.allows(5)
    assert score_levels(text, 5, scale_for(settings, "DPG 4a"), "DPG 4a").levels == (5, 1.25, 0)


# -- 1, 2. bank text through the overrides file --------------------------------------------------------
def test_the_overrides_give_dpg_4_five_components_and_the_enabling_legislation(bank):
    assert "all five components" in bank["DPG 4"].methodology
    for code in ("DPG 4a", "DPG 4b", "DPG 4c", "DPG 4d", "DPG 4e"):
        assert bank[code].evidence_requirement.startswith("The parastatal's enabling legislation")
        req = sr.required_for(code)
        assert req.groups == (("LEGAL_BASE", "RULES", "REGS", "SUBORD-INSTR"),)


def test_the_bank_equals_the_templates_except_the_known_overrides(settings):
    questions, _ = load_question_bank(settings.question_bank)
    overrides = bb.load_overrides(PROJECT_ROOT / "data" / "bank_text_overrides.yaml")
    fields, notes = bb.compare_fields_with_templates(
        questions,
        [
            PROJECT_ROOT / "scoring" / "2027" / "templates" / f"Parastatal_{s}_Template.xlsx"
            for s in ("UPD", "SC", "DPG")
        ],
        overrides,
    )
    real = [d for d in fields if d.kind not in ("template placeholder", "team override")]
    assert not real and not notes
    assert any(d.kind == "team override" for d in fields)


# -- 4. SC 6a, 6b, 7a, 7b by the agency's type ---------------------------------------------------------
def _agency(act):
    return Parastatal(
        id="AAA",
        name="Sample",
        type="water_supply_entity",
        governing_act=act,
        official_website="https://www.sample.in/",
    )


_TEXT = Path(tempfile.mkdtemp()) / "doc.txt"
_TEXT.write_text("Section 1. Nothing relevant here.", encoding="utf-8")


def _source(i, tag):
    return Source(
        citation_id=f"AAA-{i:02d}",
        parastatal_id="AAA",
        title=f"Doc {i}",
        url=f"https://example.gov.in/{i}",
        useful_for=f"[{tag}] something",
        verification_status="Verified",
        use_for_answers=True,
        content_path=str(_TEXT),
    )


def test_legal_set_is_the_act_and_rules_for_a_statutory_agency_and_three_documents_for_a_company():
    assert sr.expand_groups((("LEGAL_SET",),), "act") == [("ACT",), ("RULES",)]
    assert sr.expand_groups((("LEGAL_SET",),), "constitution") == [
        ("NOTIFICATION",),
        ("CONSTITUTION",),
        ("GENERAL-LAW",),
    ]
    for code in ("SC 6a", "SC 6b", "SC 7a", "SC 7b"):
        assert ("LEGAL_SET",) in sr.required_for(code).groups


def test_sc_6a_needs_the_rules_for_a_statute_and_the_company_documents_for_a_company():
    req = sr.required_for("SC 6a")
    statutory = _agency("Sample Water Act, 1970")
    gate = sr.check(req, statutory, [_source(1, "ACT")])
    assert gate.state == "missing" and gate.missing == ["RULES"]
    assert sr.check(req, statutory, [_source(1, "ACT"), _source(2, "RULES")]).state == "allowed"
    company = _agency("Companies Act, 2013")
    gate = sr.check(req, company, [_source(1, "ACT"), _source(2, "RULES")])
    assert gate.state == "missing" and set(gate.missing) == {
        "NOTIFICATION",
        "CONSTITUTION",
        "GENERAL-LAW",
    }
    full = [_source(1, "NOTIFICATION"), _source(2, "CONSTITUTION"), _source(3, "GENERAL-LAW")]
    assert sr.check(req, company, full).state == "allowed"


def test_the_finder_prompt_knows_the_notification_tag():
    text = (PROJECT_ROOT / "agent_setup" / "prompts" / "find-sources.md").read_text()
    assert "NOTIFICATION" in text and "GENERAL-LAW" in text


# -- 5. labels -----------------------------------------------------------------------------------------
def test_the_new_labels_are_shown_and_the_old_ones_still_read():
    assert type_label("water_supply_entity") == "Water Supply entity"
    assert type_label("public_bus_transport_operator") == "Public Bus Transport entity"
    for old in (
        "Water Supply Entity",
        "Water supply board",
        "Public Bus Transport Operator",
        "Transport corporation",
    ):
        assert canonical_type(old) in ("water_supply_entity", "public_bus_transport_operator")
    assert canonical_type("Water Supply entity") == canonical_type("Water Supply Entity")


# -- 8. the policy ---------------------------------------------------------------------------------------
def _upd_4b_sources(tmp_path, tags, readable=True):
    out = []
    for i, tag in enumerate(tags, 1):
        path = tmp_path / f"s{i}.txt"
        path.write_text("Section 1. Nothing relevant here.", encoding="utf-8")
        s = _source(i, tag)
        out.append(
            s.model_copy(
                update={
                    "content_path": str(path) if readable else None,
                    "verification_status": "Verified" if readable else "Not verified",
                }
            )
        )
    return out


def test_policy_block_is_unchanged_and_confirm_gives_a_zero_when_the_missing_document_is_not_the_test(
    tmp_path,
):
    req, agency = sr.required_for("UPD 4b"), _agency("Sample Water Act, 1970")
    rows = _upd_4b_sources(tmp_path, ["PLANS", "TARIFF"])  # AR (the annual report) is missing
    block = sr.decide_zero(req, agency, rows, policy="block")
    assert block.state == "missing" and "Missing:" in block.note
    assert sr.decide_zero(req, agency, rows).state == "missing"  # block is the default
    confirm = sr.decide_zero(req, agency, rows, policy="confirm")
    assert confirm.allowed and confirm.confirm.startswith("CONFIRM:") and "AR" in confirm.confirm


def test_policy_confirm_still_blocks_the_named_document_and_an_unreadable_source(tmp_path):
    req, agency = sr.required_for("UPD 4b"), _agency("Sample Water Act, 1970")
    named_missing = _upd_4b_sources(tmp_path, ["AR", "TARIFF"])  # PLANS is the test: it is missing
    assert sr.decide_zero(req, agency, named_missing, policy="confirm").state == "missing"
    unreadable = _upd_4b_sources(tmp_path, ["PLANS", "AR", "TARIFF"], readable=False)
    assert sr.decide_zero(req, agency, unreadable, policy="confirm").state == "unreadable"


def test_the_setting_defaults_to_block(settings):
    assert settings.missing_required_source_policy == "block"


# -- 6. reason codes -----------------------------------------------------------------------------------------
def test_there_are_eight_reasons_and_pending_ruling_is_reserved():
    assert len(rc.REASON_CODES) == 8 and len(set(rc.REASON_CODES)) == 8
    assert rc.PENDING_RULING not in rc.CODE_FOR_KIND.values()


def test_every_step_3_cause_has_a_reason():
    for kind in REASONS:
        assert rc.for_kind(kind), kind
    for kind in ("no_max", "benchmark"):
        assert kind in NOT_SCORED_REASONS and rc.for_kind(kind) == rc.LEFT_FOR_PERSON
    assert rc.for_kind("zero_gate", "The source did not open") == rc.KEY_SOURCE_INACCESSIBLE
    assert rc.for_kind("made_up") == ""  # a cause without a reason goes to the final check


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (dict(status="Insufficient Evidence", draft={}), rc.NOT_IN_SHEET),
        (
            dict(status="Human Verification Required", draft={"blocked": "placeholder"}),
            rc.LEFT_FOR_PERSON,
        ),
        (
            dict(status="Human Verification Required", draft={"pending_fetch": "a Bill"}),
            rc.LEFT_FOR_PERSON,
        ),
        (
            dict(status="Human Verification Required", draft={"source_hold": "did not open"}),
            rc.KEY_SOURCE_INACCESSIBLE,
        ),
        (
            dict(status="Insufficient Evidence", draft={"zero_state": "missing"}),
            rc.SEARCH_INCOMPLETE,
        ),
        (
            dict(status="Insufficient Evidence", draft={"zero_state": "unreadable"}),
            rc.KEY_SOURCE_INACCESSIBLE,
        ),
        (
            dict(status="Insufficient Evidence", draft={"zero_state": "blocked_by_scan"}),
            rc.KEY_SOURCE_INACCESSIBLE,
        ),
        (
            dict(status="Insufficient Evidence", draft={}, scale_note="scale mismatch: x"),
            rc.SCALE_MISMATCH,
        ),
        (
            dict(status="Insufficient Evidence", draft={}, scale_note="Score not allowed: x"),
            rc.LEFT_FOR_PERSON,
        ),
        (dict(status="Insufficient Evidence", draft={}, answer_class="R"), rc.NOT_PUBLISHED),
        (dict(status="Partially Answered", draft={}, max_score=5), rc.DOES_NOT_DECIDE),
        (dict(status="Partially Answered", draft={}, score=2.5), ""),
    ],
)
def test_step_2_maps_each_blank_cause_to_a_reason(kwargs, expected):
    assert rc.step2_reason(**{"score": None, **kwargs}) == expected


def test_a_placeholder_methodology_is_left_for_a_person_not_pending_ruling():
    got = rc.step2_reason(status="Human Verification Required", score=None, draft={"blocked": "x"})
    assert got == rc.LEFT_FOR_PERSON != rc.PENDING_RULING


def test_the_tag_round_trips_and_is_added_once():
    comment = "AI: left for a person. The AI's quote failed the check."
    tagged = rc.tag_comment(comment, rc.LEFT_FOR_PERSON)
    assert tagged.startswith(comment) and rc.parse_tag(tagged) == rc.LEFT_FOR_PERSON
    assert rc.tag_comment(tagged, rc.SCALE_MISMATCH) == tagged
    assert rc.parse_tag(comment) == "" and rc.tag_comment(comment, "") == comment
    assert rc.parse_tag("[Reason: made up]") == ""


# -- 6. Compare still reads old and new Scorer Comments ---------------------------------------------------
OLD_COMMENT = (
    "Methodology: 5 — mandatory. AI (High confidence), from Step 2 answer (Answered — Verified Source) and "
    "BWSSB-04: The Act says shall consult.\n"
    'Quote: "The Board shall consult the Corporation"\n'
    "Converted note."
)


def test_compare_reads_the_scorer_comments_the_same_with_and_without_a_reason():
    for comment in (
        OLD_COMMENT,
        OLD_COMMENT + "\n[Reason: Left for a person]",
        OLD_COMMENT.split("\nConverted")[0] + "\n[Reason: Scale mismatch]",
    ):
        quote = cmp._QUOTE.search(comment)
        assert quote and quote.group(1) == "The Board shall consult the Corporation"
        assert cmp._CONFIDENCE.search(comment).group(1) == "High"
    # a quote that is the last line before the reason still parses (the reason is on its own line)
    only = 'AI (Low confidence): x\nQuote: "y z"'
    assert cmp._QUOTE.search(rc.tag_comment(only, rc.DOES_NOT_DECIDE)).group(1) == "y z"
    cid = cmp._CITATION.search("Scored by AI | Citation BWSSB-04: The Act | model m")
    assert cid and cid.group(1) == "BWSSB-04"


def test_the_compare_workbook_lists_blank_reasons_on_a_needs_attention_sheet():
    assert any(name == "AI blank: reason" for name, _ in cmp.COLUMNS)
    step3 = cmp.step3_from_templates([])
    assert step3 == {}


# -- 3. "Agrees?" uses the tolerance ------------------------------------------------------------------------
def test_agrees_uses_the_same_tolerance_as_the_eval():
    assert cmp.SAME_SCORE == SUM_TOLERANCE
    assert ("Agrees? (within 0.02)", "agrees") in cmp.COLUMNS


# -- 7. consistency checks ----------------------------------------------------------------------------------
def test_score_consistency_flags_each_kind_of_mismatch():
    assert score_consistency("Answered — Verified Source", None, "2.5", "") != []
    assert score_consistency("Answered — Verified Source", None, "2.5", rc.DOES_NOT_DECIDE) == []
    assert score_consistency("Insufficient Evidence", 2.0, "", "")
    assert score_consistency("Not Applicable", 0.0, "", "")
    assert score_consistency("Answered — Verified Source", 5.03, "", "", 5)
    assert not score_consistency(
        "Answered — Verified Source", 5.01, "", "", 5
    )  # within the tolerance
    assert score_consistency("Answered — Verified Source", -1, "", "")
    assert not score_consistency("Answered — Verified Source", 3.33, "3.33", "", 3.33)


def test_citations_used_reads_the_main_id_and_the_ids_in_notes():
    a = Answer(
        parastatal_id="AAA",
        question_id="UPD 1a",
        citation_id="AAA-01",
        notes="CLASS: A1. ALSO: AAA-02 and AAA-03 (Act). Other sources used: AAA-04. CONFIRM: x",
    )
    assert citations_used(a) == ["AAA-01", "AAA-02", "AAA-03", "AAA-04"]


def _answer(qid, **kw):
    kw.setdefault("notes", "Evidence from Citation Sheet row AAA-01 (Doc 1) for this answer.")
    return Answer(parastatal_id="AAA", question_id=qid, **kw)


def test_final_qa_reports_the_checks_and_counts_the_reasons():
    sheet = [_source(1, "ACT")]
    answers = [
        _answer(
            "UPD 1a",
            status="Answered — Verified Source",
            citation_id="AAA-01",
            citation_url=sheet[0].url,
            rubric_band="2.5",
        ),
        _answer("UPD 1b", status="Insufficient Evidence", blank_reason=rc.NOT_IN_SHEET),
        _answer("UPD 2", status="Insufficient Evidence", blank_reason=rc.NOT_IN_SHEET),
        _answer(
            "UPD 3a", status="Human Verification Required"
        ),  # blank, no reason: the final check
        _answer("UPD 3b", status="Insufficient Evidence", proposed_score=1.0, blank_reason=""),
        _answer(
            "UPD 4a",
            status="Partially Answered",
            notes="ALSO: AAA-99 is another source we used for this.",
            blank_reason=rc.DOES_NOT_DECIDE,
        ),
    ]
    applic = {"AAA": [a.question_id for a in answers]}
    issues = qa_answers(answers, sheet, applic)
    text = " | ".join(f"{i.severity}:{i.ref}:{i.message}" for i in issues)
    assert (
        "names the band" not in text and "Answered with the band" in text
    )  # UPD 1a: band, no score, no reason
    assert re.search(r"error:AAA/UPD 3b:.*status Insufficient Evidence but a score of 1", text)
    assert re.search(r"error:AAA/UPD 4a:.*AAA-99, which is not in the Citation Sheet", text)
    assert re.search(r"warning:AAA/UPD 3a:Final check", text)
    assert "Blank scores, Not in the Citation Sheet: 2." in text
    assert "Blank scores, Final check (no reason given): 2." in text  # UPD 1a and UPD 3a
    assert collections.Counter(i.severity for i in issues)["error"] >= 3
    assert dataclasses  # (module imported for symmetry with the other test files)


# -- 9. the eval's per-row columns --------------------------------------------------------------------------
def test_eval_match_points_off_and_average_error():
    import sys

    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    import eval_report as ev

    assert (
        ev.match_text(10, 9.99) == "Yes"
        and ev.match_text(10, 9.9) == "No"
        and ev.match_text(5, None) == ""
    )
    assert (
        ev.points_off(5, 2.5) == -2.5
        and ev.points_off(2, 3) == 1
        and ev.points_off(2, None) is None
    )
    stats = ev.error_stats([(5, 2.5), (0, 1), (5, None), (2, 2)])
    assert stats == {"count": 3, "mean_abs": 1.167, "mean_signed": -0.5}
    assert ev.error_stats([(1, None)]) == {"count": 0, "mean_abs": None, "mean_signed": None}
    rows = [
        {"city": "A", "section": "UPD", "human": 5, "step2": 5, "step3": None},
        {"city": "B", "section": "SC", "human": 5, "step2": 4, "step3": 5},
    ]
    groups = [(lvl, g, len(sub)) for lvl, g, sub in ev.error_groups(rows)]
    assert groups == [
        ("Overall", "all", 2),
        ("City", "A", 1),
        ("City", "B", 1),
        ("Section", "SC", 1),
        ("Section", "UPD", 1),
    ]


# -- 10. the audit lists every column ------------------------------------------------------------------------
def test_the_audit_document_lists_every_answer_sheet_column():
    from asics_agent.workbook import SCORING_COLUMNS

    doc = (PROJECT_ROOT / "docs" / "OUTPUT_COLUMNS_AUDIT.md").read_text()
    missing = [name for name, _ in SCORING_COLUMNS if f"| {name}" not in doc]
    assert not missing, f"not in docs/OUTPUT_COLUMNS_AUDIT.md: {missing}"
    for name in ("Pending ruling", "Reviewer Decision = Agree", "3a.", "3b."):
        assert name in doc


# -- the four wrong "Must fix" lines (3 Dec run): a financial year and a question code are not citation ids ------
@pytest.mark.parametrize(
    "notes",
    [
        "CLASS: A1. ALSO: BMTC-12, FY2024-25 (the budget year). CONFIRM: x",  # BMTC SC 4b
        "CLASS: A1. Other sources used: BMTC-12 (human-verified), SC-7 (the question). CONFIRM: x",  # BMTC SC 7b
        "CLASS: A1. ALSO: BDA-12, SC-4. CONFIRM: x",  # BDA SC 4b
        "CLASS: A1. ALSO: WATCO-12 and FY2022-23. CONFIRM: x",  # WATCO SC 4b
    ],
)
def test_a_financial_year_or_a_question_code_is_not_a_citation_id(notes):
    a = Answer(parastatal_id="AAA", question_id="SC 4b", citation_id="", notes=notes)
    prefixes = {"BMTC", "BDA", "WATCO", "ALL"}
    assert all(not x.startswith(("FY", "SC-")) for x in citations_used(a, prefixes))
    assert all(x.split("-")[0] in prefixes for x in citations_used(a, prefixes))
    assert not any(x.startswith("FY") for x in citations_used(a))  # a financial year never matches


def test_a_real_missing_id_is_still_caught_and_the_four_lines_are_gone():
    sheet = [_source(1, "ACT")]  # AAA-01
    sheet[0].citation_id = "AAA-01"
    notes = "Evidence from Citation Sheet row AAA-01 (Doc 1). ALSO: AAA-99, FY2024-25, SC-7. CONFIRM: x" + " " * 30
    answers = [
        _answer("UPD 1a", status="Partially Answered", notes=notes, blank_reason=rc.DOES_NOT_DECIDE),
    ]
    issues = qa_answers(answers, sheet, {"AAA": ["UPD 1a"]})
    messages = [i.message for i in issues if i.severity == "error"]
    assert any("AAA-99" in m and "not in the Citation Sheet" in m for m in messages)
    assert not any("FY2024-25" in m or "SC-7" in m for m in messages)
