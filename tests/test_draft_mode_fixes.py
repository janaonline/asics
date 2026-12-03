"""The three small fixes: the top level within 12% of the Max Score, FORMAT FACTS, and the optional
"Copy Checked?" column. A scripted model answers; no network."""
# ruff: noqa: F811  (the fixtures imported from test_step2_zero_gate are used by name)


from openpyxl import load_workbook

from asics_agent import draft_mode as dm
from asics_agent import source_requirements as sr
from asics_agent.links import marks
from asics_agent.models import Parastatal, Source
from asics_agent.scoring.score_levels import TOP_LEVEL_TOLERANCE, score_levels
from asics_agent.sources_workbook import (
    CITATIONS_SHEET,
    COPY_CHECKED,
    read_sources_workbook,
    write_sources_workbook,
)
from tests.test_draft_mode import ask_draft  # noqa: F401  (fixture)
from tests.test_step2_zero_gate import (  # noqa: F401  (fixtures)
    FULL,
    ZERO,
    agency,
    bank,
    make_source,
)

# -- (a) the top level within 12% of the Max Score ---------------------------------------------------------------
THREE = "Score 3: the information is available.\nScore 0: it is not."


def test_a_top_level_within_12_percent_of_the_max_score_is_the_max_score():
    rule = score_levels(THREE, 3.33, scale_to_max=False)
    assert rule.kind == "levels" and rule.levels == (3.33, 0.0)
    assert rule.allows(3.33) and rule.allows(0) and not rule.allows(3.0) and not rule.allows(1.5)
    assert rule.normalise(3.0) == 3.33 and rule.normalise(0.0) == 0.0 and rule.normalise(2.0) == 2.0
    assert "treated as the Max Score" in rule.basis and TOP_LEVEL_TOLERANCE == 0.12


def test_a_gap_of_more_than_12_percent_is_not_adjusted():
    wide = score_levels(THREE, 3.6, scale_to_max=False)  # 3 against 3.6 is 16.7% below
    assert wide.kind == "free" and "below the Max Score" in wide.basis
    assert (
        score_levels("Score 5: yes.\nScore 0: no.", 2, scale_to_max=False).kind == "mismatch"
    )  # DPG 4a to 4e
    exact = score_levels("Score 5: yes.\nScore 0: no.", 5, scale_to_max=False)
    assert exact.kind == "levels" and exact.alias == ()


def test_only_dpg_7b_and_7c_change_in_the_current_bank():
    from asics_agent.categories import category_settings, load_bank
    from asics_agent.config import get_settings

    bank_, _ = load_bank(category_settings(get_settings(), "parastatal"))
    changed = sorted(
        q.id
        for q in bank_.values()
        if q.max_score
        and not q.is_rollup
        and "treated as the Max Score"
        in score_levels(q.methodology, q.max_score, scale_to_max=False).basis
    )
    assert changed == ["DPG 7b", "DPG 7c"]


def test_step2_writes_the_max_score_when_the_model_gives_the_top_level_as_written(
    ask_draft, make_source
):  # noqa: F811
    text = "The scheme details are published on the page."
    reply = {
        "sufficiency": "sufficient",
        "answer": "x",
        "proposed_score": 3,
        "citation_id": "AAA-01",
        "evidence_excerpt": "The scheme details are published",
        "notes": "CLASS: A1; CONFIDENCE: High; BAND: 3",
    }
    answer, _ = ask_draft("DPG 7c", reply, [make_source("WEB", text)], mode="strict")
    assert answer.proposed_score == 3.33 and "not allowed" not in answer.notes


# -- (b) FORMAT FACTS --------------------------------------------------------------------------------------------
def _src(cid, url, copy=""):
    return Source(citation_id=cid, parastatal_id="AAA", title="Doc", url=url, copy_type=copy)


WORDS = " ".join(["The Board publishes the document."] * 10)


def test_a_text_pdf_is_searchable_a_claude_read_scan_is_not():
    pdf = dm.format_fact(
        _src("A-01", "https://x.gov.in/a.pdf"), f"[page 1]\n{WORDS}\n[page 2]\n{WORDS}"
    )
    assert (
        pdf["kind"] == "PDF"
        and pdf["readable"]
        and pdf["pages"] == 2
        and "searchable" in pdf["note"]
    )
    scan = dm.format_fact(_src("A-02", "https://x.gov.in/b.pdf", marks.SCAN), f"[page 1]\n{WORDS}")
    assert not scan["readable"] and "not searchable" in scan["note"] and scan["copy"] == marks.SCAN
    empty = dm.format_fact(_src("A-03", "https://x.gov.in/c"), "ok")
    assert not empty["readable"] and "no readable text" in empty["note"]
    page = dm.format_fact(_src("A-04", "https://x.gov.in/d"), WORDS)
    assert (
        page["kind"] == "web page or document" and page["readable"] and page["copy"] == "plain HTTP"
    )


def test_the_line_names_each_source_and_says_how_to_credit_the_condition():
    line = dm.format_facts(
        [
            (_src("A-01", "https://x.gov.in/a.pdf"), f"[page 1]\n{WORDS}"),
            (_src("A-02", "https://x/b", marks.SCAN), WORDS),
        ]
    )
    assert line.startswith("FORMAT FACTS") and "A-01: PDF" in line and "A-02:" in line
    assert "credit it from these facts" in line and "still needs the text and a quote" in line
    assert dm.format_facts([]) == ""


def test_only_a_question_that_turns_on_a_format_mentions_it():
    assert dm.mentions_format("available in a searchable/text-readable and downloadable document")
    assert dm.mentions_format("PDF, whether searchable or scanned")
    assert not dm.mentions_format("The Board shall consult the ULG.", "Relevant Act")


def test_format_facts_reach_the_model_for_a_format_question_in_draft_mode_only(
    ask_draft, make_source
):  # noqa: F811
    nothing = {
        "sufficiency": "insufficient",
        "answer": "",
        "proposed_score": None,
        "notes": "CLASS: A1; CONFIDENCE: Low; BAND: ?",
    }
    sources = [make_source("ACT", WORDS), make_source("RULES", WORDS)]
    _, message = ask_draft("DPG 5f", nothing, sources)
    assert "FORMAT FACTS" in message and "AAA-01" in message
    _, strict = ask_draft("DPG 5f", nothing, sources, mode="strict")
    assert "FORMAT FACTS" not in strict
    _, other = ask_draft("UPD 1a", ZERO, FULL(make_source))
    assert "FORMAT FACTS" not in other  # the question does not turn on a format


# -- (c) Copy Checked? -------------------------------------------------------------------------------------------
def test_a_checked_transcription_can_support_a_zero_but_nothing_else_can():
    assert marks.cannot_support_zero(marks.join(marks.SCAN, marks.CHECK_TRANSCRIPTION))
    assert not marks.cannot_support_zero(
        marks.join(marks.SCAN, marks.CHECK_TRANSCRIPTION), checked=True
    )
    for copy in (
        marks.archived("2026-05-01"),
        marks.join(marks.SCAN, marks.PARTIAL_SCAN),
        marks.SCAN_PENDING,
    ):
        assert marks.cannot_support_zero(
            copy, checked=True
        )  # "checked" clears the transcription mark only


def _agency():
    return Parastatal(
        id="AAA",
        name="Sample Board",
        type="water_supply_entity",
        governing_act="Sample Water Act, 1970 (State Act 3 of 1970)",
        official_website="https://www.sample-board.in/",
    )


def _required(tmp_path, copy, checked):
    rows = []
    for n, tag in enumerate(("ACT", "RULES", "TCP"), start=1):
        page = tmp_path / f"p{n}.txt"
        page.write_text("Section 1. Short title.\n\nSection 2. Definitions.")
        rows.append(
            Source(
                citation_id=f"AAA-{n:02d}",
                parastatal_id="AAA",
                title=f"Doc {n}",
                url=f"https://x.gov.in/{n}",
                useful_for=f"[{tag}] x",
                verification_status="Verified",
                use_for_answers=True,
                content_path=str(page),
                copy_type=copy if n == 1 else "",
                copy_checked=checked and n == 1,
            )
        )
    return rows


def test_the_gate_lets_a_checked_transcription_stand_for_the_required_act(tmp_path):
    req = sr.required_for("UPD 1a")
    copy = marks.join(marks.SCAN, marks.CHECK_TRANSCRIPTION)
    blocked = sr.decide_zero(req, _agency(), _required(tmp_path, copy, False))
    assert blocked.state == "unreadable"
    cleared = sr.decide_zero(req, _agency(), _required(tmp_path, copy, True))
    assert cleared.state == "allowed"
    archived = sr.decide_zero(
        req, _agency(), _required(tmp_path, marks.archived("2026-05-01"), True)
    )
    assert archived.state == "unreadable"  # an archived copy is never cleared by a person's check
    assert (
        "cannot support a zero"
        not in sr.audit_zero(req, _agency(), _required(tmp_path, copy, True))["copies"]
    )


def _write(tmp_path, sources):
    path = tmp_path / "ASICS_Test_Sources.xlsx"
    paras = [_agency()]
    write_sources_workbook(path, "Sample City", paras, sources, {}, {}, [])
    return path


def test_the_column_is_written_only_when_a_source_has_it_and_is_read_back(tmp_path):
    plain = _write(tmp_path, _required(tmp_path, "plain HTTP", False))
    head = [c.value for c in load_workbook(plain)[CITATIONS_SHEET][1]]
    assert COPY_CHECKED not in head  # an ordinary workbook is unchanged
    checked = _write(
        tmp_path, _required(tmp_path, marks.join(marks.SCAN, marks.CHECK_TRANSCRIPTION), True)
    )
    head = [c.value for c in load_workbook(checked)[CITATIONS_SHEET][1]]
    assert head[-1] == COPY_CHECKED and head[-2] == "Copy Type"
    _, citations, _ = read_sources_workbook(checked, tmp_path / "evidence")
    assert {c.citation_id: c.copy_checked for c in citations}["AAA-01"] is True
    assert not any(c.copy_checked for c in citations if c.citation_id != "AAA-01")
