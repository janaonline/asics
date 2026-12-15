"""The Step 1 measurement tools: the ignore_team_links option, the team-row count and the Step 1 report by city.

Free: practice services (scripted Claude, sample pages), temp folders and made-up data. No model, no web.
"""

import copy
import json
from pathlib import Path

from openpyxl import load_workbook

from asics_agent import eval_view
from asics_agent.models import Parastatal, Source
from asics_agent.run_options import RunOptions
from asics_agent.sources_workbook import (
    sources_path,
    team_row_count,
    team_rows_text,
    workspace_for,
)

INPUTS = {"city": "sample_city_a", "only_questions": ["UPD 1"], "auto_approve": True}


def _sheet_path(services):
    return sources_path(
        workspace_for(services.settings.outputs_dir, "Sample City A"), "Sample City A"
    )


def _mark_one_row_as_the_teams(services) -> None:
    """Set Found By = Your team on every Citation Sheet row (the team's rows in a real workbook)."""
    path = _sheet_path(services)
    wb = load_workbook(path)
    ws = wb["Citation Sheet"]
    col = [c.value for c in ws[1]].index("Found By") + 1
    for r in range(2, ws.max_row + 1):
        ws.cell(r, col, "Your team")
    wb.save(path)


# -- the option -------------------------------------------------------------------------------------------
def test_the_option_is_off_by_default_and_a_normal_repeat_run_keeps_the_team_rows(
    services, monkeypatch
):
    from asics_agent.agents.sources_master import build_sources_graph

    assert RunOptions().ignore_team_links is False
    build_sources_graph(services).invoke(INPUTS)
    _mark_one_row_as_the_teams(services)
    import asics_agent.sources_workbook as sw

    copies = []
    real_apply = sw.apply_saved_copies
    monkeypatch.setattr(
        sw, "apply_saved_copies", lambda *a, **k: copies.append(a) or real_apply(*a, **k)
    )
    llm = services.llm
    llm.calls.clear()
    again = build_sources_graph(services).invoke(INPUTS)
    assert copies  # saved copies are applied when the option is off
    assert "discover_parastatals" not in llm.calls  # a repeat run builds on the workbook
    assert team_row_count(again["final_sources"]) > 0
    summary = json.loads((_sheet_path(services).parent / "sources_summary.json").read_text())
    assert summary["ignore_team_links"] is False and summary["team_rows"] > 0


def test_with_the_option_on_the_workbook_and_saved_copies_are_not_read(services, monkeypatch):
    from asics_agent.agents import initial_checks
    from asics_agent.agents.sources_master import build_sources_graph

    build_sources_graph(services).invoke(INPUTS)
    _mark_one_row_as_the_teams(services)
    path = _sheet_path(services)
    before = path.read_bytes()
    reads, copies = [], []
    real_read = initial_checks.read_sources_workbook
    monkeypatch.setattr(
        initial_checks,
        "read_sources_workbook",
        lambda *a, **k: reads.append(a) or real_read(*a, **k),
    )
    import asics_agent.sources_workbook as sw

    real_apply = sw.apply_saved_copies
    monkeypatch.setattr(
        sw, "apply_saved_copies", lambda *a, **k: copies.append(a) or real_apply(*a, **k)
    )
    llm = services.llm
    llm.calls.clear()
    clean = build_sources_graph(services).invoke(INPUTS, context=RunOptions(ignore_team_links=True))
    assert reads == [] and copies == []  # the workbook and evidence/manual were never opened
    assert "discover_parastatals" in llm.calls  # started as a new city
    assert team_row_count(clean["final_sources"]) == 0
    messages = [i.message for i in clean["final_issues"]]
    assert any("ignored" in m for m in messages)
    assert any(
        "will replace it" in m for m in messages
    )  # the old workbook is backed up, and the user is told
    assert list((path.parent / "history").glob("*.xlsx")), "the old workbook is copied to history/"
    assert path.read_bytes() != before
    summary = json.loads((path.parent / "sources_summary.json").read_text())
    assert summary["ignore_team_links"] is True and summary["team_rows"] == 0
    # the Run Info sheet says it too
    info = {r[0]: r[1] for r in load_workbook(path)["Run Info"].iter_rows(values_only=True) if r[0]}
    assert info["Clean run (team links ignored)"] == "Yes"
    assert info["Team rows in the Citation Sheet"] == "0"


def test_the_option_does_nothing_in_step_2(services, run_steps):
    run_steps("sources")
    result = run_steps("answers")  # reads the workbook as always
    assert result["answers"]


# -- the team-row count -------------------------------------------------------------------------------------
def _src(cid, by="Agent", url="https://x.gov.in/a"):
    return Source(citation_id=cid, parastatal_id="SWB", title=cid, url=url, found_by=by)


def test_the_team_row_count_and_its_line():
    assert team_row_count([]) == 0
    rows = [_src("A"), _src("B", "Your team"), _src("C", "Your team")]
    assert team_row_count(rows) == 2
    assert team_rows_text(rows) == "Rows found by your team: 2 (a clean test run shows 0)."
    assert team_rows_text([_src("A")]).startswith("Rows found by your team: 0")


# -- the Step 1 report by city ------------------------------------------------------------------------------
def _row(city, agency, question, split, links):
    return {
        "city": city,
        "parastatal": agency,
        "question": question,
        "split": split,
        "human_sources": links,
    }


def _good(cid, agency, url, title="x"):
    return Source(
        citation_id=cid,
        parastatal_id=agency,
        title=title,
        url=url,
        verification_status="Verified",
        use_for_answers=True,
    )


def _data():
    def city(sources, agencies):
        return {
            "citations": sources,
            "parastatals": {
                a: Parastatal(id=a, name=a, type="water_supply_entity", official_website=w)
                for a, w in agencies.items()
            },
            "step2": {},
        }

    return {
        "cities": {
            "Bengaluru": city(
                [
                    _good("BW-01", "BW", "https://bw.gov.in/acts/water-act.pdf"),
                    _good("BW-02", "BW", "https://bw.gov.in/annual-report-2023.html"),
                    _good("BW-03", "BW", "https://bw.gov.in/", "Home"),
                ],
                {"BW": "https://www.bw.gov.in/"},
            ),
            "Bhubaneswar": city(
                [_good("BD-01", "BD", "https://bd.gov.in/tariff-order.pdf")],
                {"BD": "https://wrong.example.org/"},
            ),
        }
    }


ROWS = [
    # Bengaluru: dev and test rows are both DEV
    _row(
        "Bengaluru", "BW", "UPD 1a", "dev", ["https://www.bw.gov.in/acts/water-act.pdf"]
    ),  # same address
    _row(
        "Bengaluru", "BW", "UPD 2a", "test", ["https://other.gov.in/files/water-act.pdf"]
    ),  # same document
    _row(
        "Bengaluru", "BW", "UPD 3a", "dev", ["https://bw.gov.in/annual-report-2021.html"]
    ),  # same site, type
    _row("Bengaluru", "BW", "UPD 4a", "dev", ["https://bw.gov.in/nothing-here"]),  # not found
    # Bhubaneswar: only the test rows are TEST
    _row("Bhubaneswar", "BD", "UPD 1a", "test", ["https://bd.gov.in/tariff-order.pdf"]),
    _row("Bhubaneswar", "BD", "UPD 2a", "dev", ["https://bd.gov.in/other.pdf"]),  # dev: not in TEST
    _row("Bhubaneswar", "BD", "UPD 3a", "test", ["https://nowhere.example/x.html"]),
]
SITES = {("Bengaluru", "BW"): "bw.gov.in", ("Bhubaneswar", "BD"): "bd.gov.in"}


def test_the_city_split_dev_is_all_bengaluru_and_test_is_only_the_bhubaneswar_test_rows():
    dev, test = eval_view.step1_report(ROWS, _data(), SITES)
    assert dev["group"].startswith("DEV") and test["group"].startswith("TEST")
    assert dev["rows"] == 4 and test["rows"] == 2  # not the Bhubaneswar dev row
    assert dev["capture"]["links"] == 4 and test["capture"]["links"] == 2


def test_link_capture_exact_soft_and_not_found():
    dev, test = eval_view.step1_report(ROWS, _data(), SITES)
    assert dev["capture"] == {"links": 4, "exact": 1, "soft": 2, "not_found": 1}
    assert test["capture"] == {"links": 2, "exact": 1, "soft": 0, "not_found": 1}


def test_soft_match_rules():
    sheet = _data()["cities"]["Bengaluru"]["citations"]
    assert (
        eval_view.soft_match(sheet, "BW", "https://elsewhere.org/a/water-act.pdf")
        == "same document"
    )
    assert eval_view.soft_match(sheet, "BW", "https://bw.gov.in/annual-report-2020.html") == (
        "same site and page type"
    )
    assert (
        eval_view.soft_match(sheet, "BW", "https://other.org/annual-report-2020.html") == ""
    )  # other host
    assert eval_view.soft_match(sheet, "BW", "https://bw.gov.in/zzz") == ""  # no page type
    unusable = [_src("X", url="https://bw.gov.in/annual-report-2023.html")]  # not Verified
    assert eval_view.soft_match(unusable, "SWB", "https://bw.gov.in/annual-report-2020.html") == ""
    assert eval_view.soft_match(sheet, "OTHER", "https://elsewhere.org/a/water-act.pdf") == ""


def test_home_page_per_agency_uses_the_evaluation_list():
    dev, test = eval_view.step1_report(ROWS, _data(), SITES)
    assert dev["homes"][0]["Home page"] == "Right" and dev["home_right"] == "1 of 1"
    assert test["homes"][0]["Home page"] == "Wrong" and test["home_right"] == "0 of 1"
    none = eval_view.step1_report(ROWS, _data(), {})[0]
    assert none["homes"][0]["Home page"].startswith("No expected domain")


def test_stage_drop_off_counts_the_link_uses():
    dev, _ = eval_view.step1_report(ROWS, _data(), SITES)
    s = dev["stages"]
    assert s["Cited (link uses)"] == 4 and s["In the sheet"] == 1 and s["Usable"] == 1
    assert s["In the sheet"] >= s["Usable"] >= s["Tagged for the question"] >= s["Used by Step 2"]


def test_the_old_numbers_do_not_change():
    from asics_agent.eval_view import load_script

    er = load_script()
    data, rows = _data(), copy.deepcopy(ROWS)
    for c in data["cities"].values():
        c["step2"] = {}
    before = (er.acquisition(rows, data), eval_view.citation_coverage(rows, data))
    snapshot = copy.deepcopy(rows)
    eval_view.step1_report(rows, data, SITES)
    assert rows == snapshot  # nothing was changed
    assert (er.acquisition(rows, data), eval_view.citation_coverage(rows, data)) == before
    assert before[0]["links_cited"] == 7 and before[1]["links"] == 7  # distinct links, as before


def test_a_city_without_a_workbook_is_left_out(tmp_path):
    import dataclasses

    from asics_agent.config import get_settings

    settings = dataclasses.replace(get_settings(), outputs_dir=tmp_path, outputs_root=tmp_path)
    groups = eval_view.step1_only(settings, ROWS)
    assert [g["rows"] for g in groups] == [0, 0]


def test_the_evaluation_only_list_is_read_by_the_eval_code_and_nothing_else():
    src = Path(__file__).resolve().parents[1] / "src" / "asics_agent"
    users = {
        p.relative_to(src).as_posix()
        for p in src.rglob("*.py")
        if "eval_expected_sites" in p.read_text() or "expected_sites" in p.read_text()
    }
    assert users == {"eval_view.py"}
    assert "EVALUATION ONLY" in (src.parents[1] / "data" / "eval_expected_sites.yaml").read_text()
