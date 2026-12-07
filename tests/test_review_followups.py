"""Follow-ups to the Reviews and Eval pages: the open-file call, the Final history, the Eval row and citation
views, the Scores draft/final switch, the Step 2 / Step 3 gap and the Arrow-safe tables. Fixtures only."""
# ruff: noqa: F811  (fixtures imported from other test modules are used by name)

import dataclasses  # noqa: F401
import json  # noqa: F401
import os  # noqa: F401

import pytest
from streamlit.testing.v1 import AppTest

from asics_agent import review_queue as rq
from asics_agent import reviews
from asics_agent.scoring import final as final_scoring
from tests.test_human_submissions import CITY, UNIT
from tests.test_reviews import _typed_codes, needs_calc, settings  # noqa: F401  (fixtures)


def reviews_open_script():
    import streamlit as st

    import reviews_page

    reviews_page.render(st.session_state["settings"], st.session_state["open_file"])


def _decision(code, score=2.5):
    return {
        "city": CITY,
        "parastatal": UNIT,
        "question": code,
        "draft_score": 0.0,
        "decision": "Change",
        "reviewer_score": score,
        "final_score": score,
        "label": "Change",
        "comment": "c",
        "category": "parastatal",
        "source": "t.xlsx",
        "at": "2026-12-07T10:00:00",
    }


def _saved(settings):
    codes = _typed_codes(settings, "UPD", 1)
    queue = [{**_decision(codes[0]), "confidence": "Needs confirmation"}]
    reviews.import_decisions(settings.outputs_root, queue, category="parastatal", source="t.xlsx")
    return codes


# -- 1. the open-file call ---------------------------------------------------------------------------------------
@needs_calc
def test_writing_the_final_files_renders_the_page_and_opens_each_file_on_this_computer(
    settings, monkeypatch
):
    monkeypatch.delenv("ASICS_HOSTED", raising=False)
    _saved(settings)
    opened = []
    at = AppTest.from_function(reviews_open_script, default_timeout=300)
    at.session_state["settings"] = settings
    at.session_state["open_file"] = opened.append
    at.run()
    assert not at.exception, at.exception
    at.button(key="reviews_final").click().run()
    assert not at.exception, at.exception  # the TypeError was can_open() with no argument
    assert any("Wrote" in s.value for s in at.success)
    assert sorted(p.name for p in opened) == [
        f"PARASTATAL_{s}_FINAL.xlsx" for s in ("DPG", "SC", "UPD")
    ]


@needs_calc
def test_a_hosted_run_offers_downloads_and_never_opens_a_file(settings, monkeypatch):
    monkeypatch.setenv("ASICS_HOSTED", "1")
    _saved(settings)
    opened = []
    at = AppTest.from_function(reviews_open_script, default_timeout=300)
    at.session_state["settings"] = settings
    at.session_state["open_file"] = opened.append
    at.run()
    at.button(key="reviews_final").click().run()
    assert not at.exception, at.exception
    assert opened == []
    assert any(d.proto.label.startswith("Download") for d in at.get("download_button"))


def test_every_page_passes_the_open_file_function_to_can_open():
    """can_open takes the function: no call in the code base may leave it out."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    files = [*root.glob("*.py"), *(root / "src").rglob("*.py")]
    bad = [f.name for f in files if re.search(r"can_open\(\s*\)", f.read_text(encoding="utf-8"))]
    assert not bad, bad


# -- 2. the Final history ----------------------------------------------------------------------------------------
@needs_calc
def test_writing_the_final_files_twice_with_no_new_decision_adds_no_history_copy(settings):
    codes = _typed_codes(settings, "UPD", 1)
    one = [_decision(codes[0])]
    first = final_scoring.build_final(settings, one, sections=("UPD",))
    path = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, "UPD")
    history = path.parent / "history"
    assert first.unchanged == [] and not list(history.glob("*")) if history.exists() else True
    stamp = path.stat().st_mtime_ns
    second = final_scoring.build_final(settings, one, sections=("UPD",))
    assert second.unchanged == [path] and second.paths == [path]
    assert path.stat().st_mtime_ns == stamp  # not rewritten
    assert not (
        history.exists() and list(history.glob("PARASTATAL_UPD_FINAL_*.xlsx"))
    )  # no archive copy
    third = final_scoring.build_final(settings, one, sections=("UPD",))
    assert third.unchanged == [path] and not (history.exists() and list(history.glob("*")))


@needs_calc
def test_a_changed_decision_or_a_changed_draft_still_rewrites_and_archives(settings):
    codes = _typed_codes(settings, "UPD", 1)
    final_scoring.build_final(settings, [_decision(codes[0], 2.5)], sections=("UPD",))
    path = final_scoring.final_path(settings.scoring_dir, settings.scoring_code, "UPD")
    changed = final_scoring.build_final(settings, [_decision(codes[0], 1.25)], sections=("UPD",))
    assert changed.unchanged == []
    assert len(list((path.parent / "history").glob("PARASTATAL_UPD_FINAL_*.xlsx"))) == 1
    rows = {(r["Question"], r["Agency"]): r for r in final_scoring.read_final(path)}
    assert rows[(codes[0], UNIT.casefold())]["Final score"] == 1.25
    # a different draft in the AI file (the AI workbook changed) is a change too
    assert not final_scoring.same_as_file([], path)
    assert final_scoring.same_as_file.__doc__


def test_the_page_text_says_no_change_when_the_files_were_identical():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "reviews_page.py").read_text()
    assert "No change:" in text and "report.unchanged" in text


# -- 7. Arrow-safe tables ----------------------------------------------------------------------------------------
def _arrow_ok(frame):
    import pyarrow as pa

    pa.Table.from_pandas(frame)  # raises ArrowTypeError for a mixed object column
    return True


def test_a_column_of_numbers_and_empty_text_fails_in_arrow_and_arrow_safe_fixes_it():
    import pandas as pd
    import pyarrow as pa

    from asics_agent.frames import arrow_safe

    raw = pd.DataFrame({"City": ["A", "B", "C"], "UPD scored": [5.0, "", 7.5]}).astype(object)
    with pytest.raises(pa.ArrowInvalid if hasattr(pa, "ArrowInvalid") else Exception):
        _arrow_ok(raw)
    safe = arrow_safe(raw)
    assert _arrow_ok(safe)
    assert str(safe["UPD scored"].dtype) == "float64"  # still numeric, so it sorts as numbers
    assert safe["UPD scored"].isna().tolist() == [
        False,
        True,
        False,
    ]  # the "" is a real empty value
    assert safe.sort_values("UPD scored")["City"].tolist() == ["A", "C", "B"]
    assert safe["City"].tolist() == ["A", "B", "C"]


def test_only_a_column_that_really_mixes_words_and_numbers_becomes_text():
    import pandas as pd

    from asics_agent.frames import arrow_safe

    raw = pd.DataFrame(
        {
            "numbers": [1, "", 2.5, None],
            "words": ["a", "", "b", None],
            "both": [1, "NA", 2.5, ""],  # NA / ? beside numbers (the Questions view)
            "empty": ["", "", None, ""],
            "bools": [True, False, True, False],
            "plain": [1.5, 2.5, 3.5, 4.5],
        }
    ).astype({"numbers": object, "words": object, "both": object, "empty": object})
    safe = arrow_safe(raw)
    assert _arrow_ok(safe)
    assert str(safe["numbers"].dtype) == "float64" and safe["numbers"].isna().tolist() == [
        False,
        True,
        False,
        True,
    ]
    assert safe["words"].isna().tolist() == [
        False,
        True,
        False,
        True,
    ]  # empty text is a real empty value
    assert safe["words"].dropna().tolist() == ["a", "b"]
    assert safe["both"].tolist() == ["1", "NA", "2.5", ""]  # the one case that becomes text
    assert safe["empty"].isna().all()
    assert str(safe["bools"].dtype) == "bool" and str(safe["plain"].dtype) == "float64"
    assert raw["numbers"].tolist() == [1, "", 2.5, None]  # the input is not changed


def test_the_scores_page_consolidated_table_is_arrow_safe():
    """The Parastatals view: '<section> scored' holds a number or '' (not scored yet)."""
    import compare_page
    from asics_agent.scoring import consolidated as cons

    table = cons.Table(
        [
            "City",
            "Parastatal",
            "Type",
            "UPD scored",
            "UPD max",
            "Overall (out of 10)",
            "Sections scored",
        ],
        [
            ["Bengaluru", "BDA", "da", 5.0, 10.0, 5.0, "1 of 1"],
            ["Bengaluru", "BMTC", "bus", "", "", "", "0 of 1"],
        ],
    )
    frame = compare_page._frame(table)
    assert _arrow_ok(frame)
    assert str(frame["UPD scored"].dtype) == "float64"
    import pandas as pd

    assert not _is_arrow_safe(
        pd.DataFrame(table.rows, columns=table.headers).astype(object)
    )  # the old frame


def _is_arrow_safe(frame):
    try:
        return _arrow_ok(frame)
    except Exception:
        return False


def test_the_reviews_and_eval_pages_render_with_no_arrow_warning(settings, tmp_path, caplog):
    import logging

    from tests.test_review_pages import _run, eval_script, reviews_script
    from tests.test_reviews import DECISIONS, _workbook

    caplog.set_level(logging.WARNING)
    book = _workbook(tmp_path / "Reviewed.xlsx", DECISIONS)
    at = AppTest.from_function(reviews_script, default_timeout=120)
    at.session_state["settings"] = settings
    at.run()
    at.file_uploader(key="reviews_upload").set_value(
        [
            (
                book.name,
                book.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        ]
    ).run()
    assert not at.exception, at.exception
    # the "draft changed" table mixes "" with numbers when the current answers hold an empty cell
    summary = reviews.summarize(
        reviews.read_queue(book),
        {
            (rq._norm("Sample Board"), rq._norm("UPD 1a")): "",
            (rq._norm("Sample Board"), rq._norm("UPD 3")): 2,
        },
    )
    assert summary.changed_since_draft
    root = settings.outputs_dir
    _run(root, "Bengaluru", "20261203-140004-55bb", "draft")
    ev = AppTest.from_function(eval_script, default_timeout=120)
    ev.session_state["settings"] = settings
    ev.run()
    assert not ev.exception, ev.exception
    assert not [
        r for r in caplog.records if "Arrow" in r.getMessage() or "Serialization" in r.getMessage()
    ]


# -- 4. the Eval page: row view, citation view, headline number --------------------------------------------------
def _source(
    cid, url, *, verified=True, use=True, tags=("UPD 1a",), human=False, found="Agent", unit="AAA"
):
    from asics_agent.models import Source

    return Source(
        citation_id=cid,
        parastatal_id=unit,
        title="t",
        url=url,
        verification_status="Verified" if verified else "Not verified",
        use_for_answers=use,
        question_ids=list(tags),
        human_verified=human,
        found_by=found,
    )


STEP2 = {
    "notes": "Evidence from Citation Sheet row AAA-01 (Doc). ALSO: AAA-02. Citations reviewed: AAA-01, AAA-02, AAA-03.",
    "cid": "AAA-01",
}


@pytest.mark.parametrize(
    "cits, step2, stage, reason",
    [
        ([], STEP2, "Not in the sheet", "Not in the Citation Sheet"),
        (
            [_source("AAA-09", "https://x.gov.in/a", verified=False)],
            STEP2,
            "In the sheet",
            "In the sheet but not Verified",
        ),
        (
            [_source("AAA-09", "https://x.gov.in/a", use=False)],
            STEP2,
            "In the sheet",
            "Use for Answers = No",
        ),
        (
            [_source("AAA-09", "https://x.gov.in/a", tags=("UPD 2",))],
            STEP2,
            "Usable",
            "not tagged for this question",
        ),
        (
            [_source("AAA-09", "https://x.gov.in/a")],
            STEP2,
            "Tagged for the question",
            "did not read it",
        ),
        (
            [_source("AAA-03", "https://x.gov.in/a")],
            STEP2,
            "Read by Step 2",
            "not used in the answer",
        ),
        (
            [_source("AAA-01", "https://x.gov.in/a")],
            STEP2,
            "Used by Step 2",
            "Used by the Step 2 answer",
        ),
        (
            [_source("AAA-02", "https://x.gov.in/a")],
            STEP2,
            "Used by Step 2",
            "Used by the Step 2 answer",
        ),  # an ALSO id
    ],
)
def test_a_cited_link_is_followed_stage_by_stage_and_the_reason_is_the_first_stage_it_fails(
    cits, step2, stage, reason
):
    from asics_agent import eval_view

    got = eval_view.classify_link(cits, "UPD 1a", step2)
    assert got["stage"] == stage and reason in got["reason"]
    assert got["in_sheet"] is bool(cits)


def test_the_best_matching_row_wins_and_the_all_parastatals_rows_count():
    from asics_agent import eval_view

    weak = _source("AAA-09", "https://x.gov.in/a", verified=False)
    strong = _source("AAA-01", "https://x.gov.in/a")
    both = eval_view.classify_link([weak, strong], "UPD 1a", STEP2)
    assert both["id"] == "AAA-01" and both["stage"] == "Used by Step 2"
    shared = _source("ALL-01", "https://x.gov.in/a", unit="All parastatals")
    assert eval_view._matches([shared], "AAA", "https://www.x.gov.in/a/#top") == [
        shared
    ]  # the same page, written differently
    assert eval_view._matches([shared], "AAA", "https://x.gov.in/b") == []


def _data(cits):
    from types import SimpleNamespace as NS

    return {
        "cities": {
            "City": {
                "citations": cits,
                "step2": {
                    ("AAA", "UPD 1a"): {
                        **STEP2,
                        "score": 2.5,
                        "confidence": "Needs confirmation",
                        "checked": "Basis: x",
                    },
                    ("AAA", "UPD 1b"): {"score": None, "confidence": "", "checked": ""},
                },
                "rows": {
                    ("AAA", "UPD 1a"): NS(ai_score=5.0, ai_score_from="Step 3", ai_level="Medium"),
                    ("AAA", "UPD 1b"): NS(ai_score=None, ai_score_from="", ai_level=""),
                },
            }
        }
    }


ROWS = [
    {
        "city": "City",
        "parastatal": "AAA",
        "question": "UPD 1a",
        "section": "UPD",
        "human_score": 5.0,
        "human_sources": ["https://x.gov.in/a", "https://x.gov.in/b#frag"],
    },
    {
        "city": "City",
        "parastatal": "AAA",
        "question": "UPD 1b",
        "section": "UPD",
        "human_score": 2.5,
        "human_sources": ["https://x.gov.in/a", "https://x.gov.in/c"],
    },
]


def test_the_headline_counts_each_link_once_and_splits_app_alone_from_the_teams_links():
    from asics_agent import eval_view

    cits = [
        _source("AAA-01", "https://x.gov.in/a"),
        _source("AAA-02", "https://x.gov.in/b", human=True, found="Your team"),
        _source("AAA-03", "https://x.gov.in/c", verified=False),
    ]
    cov = eval_view.citation_coverage(ROWS, _data(cits))
    assert cov == {
        "links": 3,
        "in_sheet": 3,
        "usable": 2,
        "app_alone": 1,
        "not_captured": 1,
        "with_team": 2,
    }
    assert (
        cov["app_alone"] <= cov["with_team"] <= cov["links"]
        and cov["with_team"] + cov["not_captured"] == cov["links"]
    )
    view = eval_view.citation_view(ROWS, _data(cits))
    assert len(view) == 4  # one row per question and link: the link /a is cited twice
    assert [r["Reason"][:12] for r in view if r["Link"].endswith("/c")] == ["In the sheet"]


def test_the_row_view_has_one_row_per_question_with_match_points_off_and_confidence():
    from asics_agent import eval_view

    rows = eval_view.rows_view(ROWS, _data([]))
    assert [
        (
            r["Question"],
            r["Person's score"],
            r["Step 2 score"],
            r["Step 3 score"],
            r["Match"],
            r["Points off"],
            r["Confidence"],
        )
        for r in rows
    ] == [
        (
            "UPD 1a",
            5.0,
            2.5,
            5.0,
            "Yes",
            0.0,
            "Medium",
        ),  # Step 3 matches the person; the level is Step 3's
        ("UPD 1b", 2.5, None, None, "", None, ""),  # the AI left it blank
    ]
    assert set(rows[0]) == {
        "City",
        "Agency",
        "Question",
        "Section",
        "Person's score",
        "Step 2 score",
        "Step 3 score",
        "Match",
        "Points off",
        "Confidence",
    }


def test_the_headline_reproduces_the_eval_figures_on_the_real_data():
    """15 of 106 cited links found by the app alone, 77 of 106 with the team's links added (the eval report)."""
    from pathlib import Path

    import yaml

    from asics_agent import eval_view
    from asics_agent.config import PROJECT_ROOT

    if not (
        PROJECT_ROOT
        / "outputs"
        / "Parastatal"
        / "cities"
        / "Bengaluru"
        / "ASICS_Bengaluru_Sources.xlsx"
    ).exists():
        pytest.skip("the real Sources workbooks are not in this checkout")
    er = eval_view.load_script()
    rows = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text())["rows"]
    data = er.load_everything()
    cov = eval_view.citation_coverage(rows, data)
    assert (cov["app_alone"], cov["with_team"], cov["links"]) == (15, 77, 106)
    assert cov["not_captured"] == 29
    acq = er.acquisition(rows, data)  # the eval report's own count agrees
    assert (
        acq["found by the app"],
        acq["human-verified"] + acq["found by the app"],
        acq["links_cited"],
    ) == (15, 77, 106)
    # docs/CITATION_GAP_REPORT.md counts a wider set (225 cited sources on 139 rows; 175 in the sheet; 159 usable).
    # data/eval_set.yaml holds 158 row-and-link pairs on 102 rows, so those three figures cannot be reproduced from
    # it. The same stages on the eval set:
    view = eval_view.citation_view(rows, data)
    assert (
        len(view) == 158
        and sum(r["In the sheet"] == "Yes" for r in view) == 136
        and sum(r["Usable"] == "Yes" for r in view) == 127
    )
    assert len({(r["City"], r["Agency"], r["Question"]) for r in view}) == 102
    doc = (Path(PROJECT_ROOT) / "docs" / "CITATION_GAP_REPORT.md").read_text()
    assert "225 sources" in doc and "139 of them cite at least one source" in doc


def eval_script2():
    import streamlit as st

    import eval_page

    eval_page.render(st.session_state["settings"], None)


def test_the_eval_page_has_the_headline_the_row_view_the_citation_view_filters_and_downloads(
    settings, monkeypatch, tmp_path
):
    from asics_agent import draft_eval, eval_view
    from tests.test_review_pages import _run

    _run(settings.outputs_dir, "Bengaluru", "20261124-000000-aaaa", None)
    _run(settings.outputs_dir, "Bengaluru", "20261204-000000-bbbb", "draft")
    table = draft_eval.table(
        [
            draft_eval.Item(
                city="Bengaluru", section="UPD", step="Step 2", golden=5, score=5, level="High"
            )
        ]
    )
    cits = [
        _source("AAA-01", "https://x.gov.in/a"),
        _source("AAA-02", "https://x.gov.in/b", human=True, found="Your team"),
    ]
    data = _data(cits)

    def fake(settings, **kw):
        return {
            "strict": {"Step 2": table},
            "draft": {"Step 2": table, "Step 3": table},
            "excel": tmp_path / "e.xlsx",
            "rows": 2,
            "row_view": eval_view.rows_view(ROWS, data),
            "citation_view": eval_view.citation_view(ROWS, data),
            "citation_coverage": eval_view.citation_coverage(ROWS, data),
        }

    monkeypatch.setattr(eval_view, "compute", fake)
    at = AppTest.from_function(eval_script2, default_timeout=120)
    at.session_state["settings"] = settings
    at.run()
    at.button(key="eval_run").click().run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {
        "Found by the app alone": "1 of 3",
        "With the team's links added": "2 of 3",
        "Not captured": "1 of 3",
    }
    assert [t.label for t in at.tabs] == ["Numbers", "Rows", "Citations"]
    labels = {m.label for m in at.multiselect}
    assert {"City", "Section", "Match", "Confidence", "Reason"} <= labels
    assert any(d.proto.label == "Download as CSV" for d in at.get("download_button"))
    # a filter keeps the results on screen (they live in the session) and narrows the rows
    at.multiselect(key="eval_f_match").set_value(["No"]).run()
    assert not at.exception and at.session_state["eval_result"] is not None
    assert any("0 of 2 rows" in c.value for c in at.caption)
    at.multiselect(key="eval_f_match").set_value(["(AI left it blank)"]).run()
    assert any("1 of 2 rows" in c.value for c in at.caption)
