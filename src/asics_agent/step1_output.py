"""The end of Step 1: write the Sources workbook, links.db and sources_summary.json, and build them again from saved work.

`write_step1_outputs` is the ONE function the graph's last node and `scripts/finalize_from_saved.py` both call, so a workbook
built from saved work is made by the same code as a normal one. Nothing here calls a model, the network or a fetch.
"""

import logging
from datetime import datetime
from pathlib import Path

from asics_agent import run_state
from asics_agent.links.database import write_links_db
from asics_agent.sources_workbook import sources_path, write_sources_workbook
from asics_agent.workbook import write_json

FINAL, PRE_FINAL = "final_input", "pre_final"


def write_step1_outputs(*, workspace, run, parastatals, sources, questions, applicability, issues, tool_urls, unit_label, run_info_rows, summary):
    """(workbook path, [problems with the two small side files]). The workbook is written first; a failure in links.db or the summary
    is logged and returned, and never costs the workbook."""
    workspace = Path(workspace)
    path = write_sources_workbook(
        sources_path(workspace, run.city_name), run.city_name, parastatals, sources, questions, applicability, issues,
        unit_label=unit_label, run_info=run_info_rows,
    )  # fmt: skip
    problems = []
    for name, write in (
        ("links.db", lambda: write_links_db(workspace / "links.db", sources, set(tool_urls), (), issues)),
        ("sources_summary.json", lambda: write_json(workspace / "sources_summary.json", summary)),
    ):
        try:
            write()
        except Exception as exc:
            logging.exception("could not write %s", name)
            problems.append(f"{name}: {type(exc).__name__}: {exc}")
    return path, problems


def payload(stage, *, run, category, parastatals, sources, questions, applicability, issues, tool_urls, unit_label, run_info_rows, summary, scans_read=True) -> dict:
    return {
        "stage": stage,
        "category": category,
        "scans_read": scans_read,
        "run": run.model_dump(mode="json"),
        "unit_label": unit_label,
        "parastatals": run_state.dump(parastatals),
        "sources": run_state.dump(sources),
        "issues": run_state.dump(issues),
        "tool_urls": sorted(tool_urls),
        "applicability": applicability,
        "question_ids": list(questions),
        "run_info_rows": [list(r) for r in run_info_rows],
        "summary": summary,
    }


class SavedWorkError(RuntimeError):
    """Nothing usable was saved in this folder, or the saved work cannot be written without a decision (plain English)."""


def _settings_for(category):
    from asics_agent.categories import category_settings
    from asics_agent.config import get_settings

    base = get_settings()
    return category_settings(base, category) if category else base


def _free_steps(data: dict, settings, questions) -> dict:
    """What the end step does after reading scans and before writing, for work saved before it: the website rule and the
    final checks. Both are plain code. Scans are NOT read (that is a paid step): they stay 'needs human read'."""
    from asics_agent.agents.final_qa import qa_sources
    from asics_agent.agents.website_rule import apply_website_rule

    parastatals = run_state.load_parastatals(data["parastatals"])
    sources = run_state.load_sources(data["sources"])
    issues = run_state.load_issues(data["issues"])
    sources, rule_issues, _ = apply_website_rule(parastatals, sources)
    researched = {p.id for p in parastatals if p.include}
    confirmed = {p.id: p.official_website for p in parastatals if p.website_status == "confirmed" and p.official_website}
    issues = [*issues, *rule_issues, *qa_sources([s for s in sources if s.parastatal_id in researched], set(data["tool_urls"]), confirmed)]
    from asics_agent.models import Issue

    issues.append(Issue(phase="links", severity="warning", audience="team", message=(
        "This workbook was built from saved work after the run stopped. Scanned PDFs were not read in this build: they are "
        "marked 'needs human read'. Run Step 1 again with the resume option if they matter."
    )))  # fmt: skip
    data = dict(data, sources=run_state.dump(sources), issues=run_state.dump(issues), scans_read=False)
    return data


def _parts_payload(rs, settings) -> dict:
    """The last fallback: no pre_final / final_input, only the per-step files."""
    from asics_agent.agents.common import dedupe_sources
    from asics_agent.models import ALL_PARASTATALS  # noqa: F401

    run_json, review = rs.read("run"), rs.read("review")
    if not run_json or not review:
        raise SavedWorkError("the folder has no run.json / review.json: nothing was saved before the stop")
    sources, issues, tool_urls = [], [], set()
    for f in [rs.path("shared_laws"), *rs.agency_files()]:
        saved = rs.read(f.stem)
        if saved:
            sources += run_state.load_sources(saved["sources"])
            issues += run_state.load_issues(saved["issues"])
            tool_urls |= set(saved.get("tool_urls", []))
    if not rs.agency_files():
        raise SavedWorkError("no agency was finished before the stop: there is nothing to build a workbook from")
    from asics_agent import run_info
    from asics_agent.bank_version import bank_version
    from asics_agent.categories import load_bank

    questions, _ = load_bank(settings)
    bank = bank_version(settings.question_bank, questions) if questions else None
    sources = dedupe_sources(sources)
    rows = run_info.rows_for("Step 1: Find sources", settings, bank, run_id=run_json["run"]["run_id"], model=settings.model)
    return {
        "stage": "parts", "category": run_json.get("category", ""), "run": run_json["run"], "unit_label": settings.unit_label,
        "parastatals": review["parastatals"], "sources": run_state.dump(sources), "issues": run_state.dump(issues),
        "tool_urls": sorted(tool_urls), "applicability": review.get("applicability", {}), "question_ids": list(questions),
        "run_info_rows": [list(r) for r in rows], "summary": {"built_from": "saved work", "counts": {"sources": len(sources)}},
    }  # fmt: skip


def build_from_saved(workspace, *, force: bool = False) -> dict:
    """Build the city's Sources workbook from `<workspace>/run_state/`. Free. Returns {"path", "stage", "problems", "agencies"}.
    Uses final_input.json, else pre_final.json (then the website rule and final checks run again), else the per-step files."""
    from asics_agent.categories import load_bank
    from asics_agent.models import RunContext

    workspace = Path(workspace)
    rs = run_state.RunState(workspace)
    if not rs.exists():
        raise SavedWorkError(f"{workspace} has no run_state folder: nothing was saved there")
    run_json = rs.read("run") or {}
    settings = _settings_for(run_json.get("category", ""))
    data = rs.read(FINAL)
    saved_at = (data or {}).get("saved_at", "")
    if data is None and (pre := rs.read(PRE_FINAL)) is not None:
        data, saved_at = _free_steps(pre, settings, None), pre.get("saved_at", "")
    elif data is None:
        data = _free_steps(_parts_payload(rs, settings), settings, None)
        saved_at = max((rs.read(f.stem) or {}).get("saved_at", "") for f in rs.agency_files())
    questions, _ = load_bank(settings)
    missing = [q for q in data["question_ids"] if q not in questions]
    if missing:
        raise SavedWorkError(f"the question bank changed since the run: {len(missing)} saved question(s) are gone ({', '.join(missing[:3])})")
    book = sources_path(workspace, data["run"]["city_name"])
    if book.exists() and not force and saved_at and datetime.fromtimestamp(book.stat().st_mtime) > datetime.fromisoformat(saved_at):
        raise SavedWorkError(f"{book.name} is newer than the saved work; nothing was changed. Use --force to replace it (the old one is copied to history/).")
    path, problems = write_step1_outputs(
        workspace=workspace, run=RunContext.model_validate(data["run"]), parastatals=run_state.load_parastatals(data["parastatals"]),
        sources=run_state.load_sources(data["sources"]), questions=questions, applicability=data["applicability"],
        issues=run_state.load_issues(data["issues"]), tool_urls=set(data["tool_urls"]), unit_label=data["unit_label"],
        run_info_rows=[tuple(r) for r in data["run_info_rows"]], summary=data["summary"],
    )  # fmt: skip
    return {"path": path, "stage": data["stage"], "problems": problems, "agencies": len(rs.agency_files()), "scans_read": data.get("scans_read", True)}
