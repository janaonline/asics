"""Run Step 1 (find parastatals and sources) or Step 2 (answer questions) for one or more
cities from the city register.

Examples:
    # Free: validate inputs and show which questions apply, for every city
    uv run python scripts/run_pipeline.py --step sources --all-cities --checks-only

    # Step 1 for one city: find its parastatals, rate websites, build the Citation Sheet
    uv run python scripts/run_pipeline.py --step sources --city Bengaluru

    # (the research team reviews outputs/cities/Bengaluru/ASICS_Bengaluru_Sources.xlsx)

    # Step 2: answer questions using only that Citation Sheet
    uv run python scripts/run_pipeline.py --step answers --city Bengaluru --pillar DPG

    # Another category (agent_setup/categories/ulg.md): the same steps, its own settings
    uv run python scripts/run_pipeline.py --category ulg --step sources --city Surat
"""

import argparse
import sys
import time
from pathlib import Path

from asics_agent.categories import category_settings
from asics_agent.cities import load_register, slugify
from asics_agent.config import get_settings
from asics_agent.legacy_names import old_option
from asics_agent.reporting import (
    answer_summary,
    headline,
    review_flags,
    severity_label,
    team_issues,
)
from asics_agent.run_options import RunOptions
from asics_agent.runner import BatchRun
from asics_agent.services import ALLOWED_MODELS, default_services
from asics_agent.usage import METER
from asics_agent.workbook import city_outcome


def ask(prompt: str, options: dict[str, str]) -> str:
    """Numbered menu; re-asks until the answer is valid. Enter picks option 1."""
    keys = list(options)
    print()
    for n, key in enumerate(keys, 1):
        print(f"  {n}. {options[key]}")
    while True:
        answer = input(f"{prompt} [1-{len(keys)}, Enter = 1]: ").strip()
        if not answer:
            return keys[0]
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]
        print(f"  Please type a number from 1 to {len(keys)}.")


def review_scope(payload: dict) -> dict:
    print(
        "\n" + "=" * 70 + "\nPARASTATALS FOUND: REVIEW BEFORE SOURCES ARE RESEARCHED\n" + "=" * 70
    )
    for p in payload["parastatals"]:
        pid, check = p["id"], p.get("website_check") or {}
        flag = "".join(f"  [{f}]" for f in review_flags(p))
        print(
            f"\n{p['name']} ({pid}){flag}  found by: {p['found_by']}, "
            f"{len(payload['applicability'].get(pid, []))} questions"
        )
        if p.get("why_included"):
            print(f"  Why:     {p['why_included']}")
        print(
            f"  Website: {p.get('official_website') or 'not confirmed'}"
            + (f"  [{check.get('score')}/100, {check.get('band')}]" if check else "")
        )
        print(f"  Act:     {p.get('governing_act') or 'not found'}")
        print(f"  Status:  {p.get('current_status') or 'unknown'}")
        for issue in payload["issues"]:
            if issue.get("audience") == "team" and issue.get("ref") == pid:
                print(f"  ! {issue['message']}")
    choice = ask(
        "What next?",
        {
            "approve": "Continue with the included parastatals (NEEDS REVIEW ones stay out)",
            "edit": "Choose which ones to research (type IDs, including NEEDS REVIEW ones)",
            "stop": "Stop here (no research)",
        },
    )
    if choice != "edit":
        return {"action": choice}
    ids = list(payload["applicability"])
    while True:
        typed = input(f"Which ones? Type IDs separated by commas ({', '.join(ids)}): ")
        keep = [p.strip().upper() for p in typed.split(",") if p.strip().upper() in ids]
        if keep:
            return {"action": "edit", "parastatals": keep}
        print("  None of those matched. Please try again.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument(
        "--city",
        action="append",
        help="City name from the city register (repeat for several cities)",
    )
    which.add_argument(
        "--all-cities",
        action="store_true",
        help="Every city marked to include in the city register",
    )
    parser.add_argument(
        "--step",
        choices=["sources", "answers"],
        required=True,
        help="sources = Step 1: find parastatals and build the Citation Sheet; "
        "answers = Step 2: answer questions from the reviewed Citation Sheet",
    )
    parser.add_argument(
        "--base-workbook",
        help="Step 1: previous-phase workbook whose Citation Sheet to re-check; "
        "Step 2: workbook to write the answers into (one city only)",
    )
    parser.add_argument(
        "--category",
        help="The ASICS category (agent_setup/categories/<name>.md), e.g. parastatal or ulg. "
        "Default: ASICS_CATEGORY, else parastatal",
    )
    parser.add_argument("--vertical", help=argparse.SUPPRESS)  # old name
    parser.add_argument("--parastatal", action="append", help="Limit to parastatal ID(s)")
    parser.add_argument("--pillar", action="append", help="Limit to pillar code(s): UPD, DPG, SC")
    parser.add_argument("--questions", help='Comma-separated IDs, e.g. "UPD 1, DPG 5a"')
    parser.add_argument("--auto-approve", action="store_true", help="Skip the review pause")
    parser.add_argument(
        "--checks-only",
        action="store_true",
        help="Run initial checks and applicability only (no web research)",
    )
    parser.add_argument(
        "--llm-bank-review",
        action="store_true",
        help="Also ask Claude to review the question bank for problems",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Also show technical messages for developers"
    )
    tuning = parser.add_argument_group("run options (override agent_setup/agents and .env)")
    tuning.add_argument(
        "--model", choices=ALLOWED_MODELS, help="Claude model for every agent in this run"
    )
    tuning.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    tuning.add_argument(
        "--web-searches",
        type=int,
        help="web searches / fetches per call, every agent (beats ASICS_FIND_SOURCES_MAX_USES)",
    )
    tuning.add_argument("--max-tool-calls", type=int, help="tool calls per agent call")
    tuning.add_argument(
        "--full-refresh",
        action="store_true",
        help="Step 1: search again for agencies and every question, even ones the city's "
        "Sources workbook already has verified sources for",
    )
    tuning.add_argument(
        "--ignore-team-links",
        action="store_true",
        help="Step 1, for measuring only: do not read the city's Sources workbook or evidence/manual "
        "(set ASICS_OUTPUTS_DIR to a scratch folder first)",
    )
    tuning.add_argument(
        "--deep-crawl",
        action="store_true",
        help="Step 1: also crawl each confirmed official website deeply (child links, PDF, xlsx, docx) after "
        "the menu pass and add the best pages to the Citation Sheet. Slower and costs more (one assessor "
        "call per page added, at most the per-agency cap). Scans are never sent for model reading.",
    )
    tuning.add_argument(
        "--decision-tool",
        action="store_true",
        help="Step 1 with --deep-crawl: the Gemini decision tool chooses the pages instead of the old rules. Needs "
        "GEMINI_API_KEY set in this terminal; the run does not start without it.",
    )
    tuning.add_argument(
        "--resume",
        type=Path,
        metavar="FOLDER",
        help="Step 1: carry on in the folder of a run that stopped (a clean run's folder under outputs/_eval_runs/, or an outputs "
        "folder). The review, the agencies already researched and the saved Claude answers (run_state/) are reused, so a "
        "retry does not pay for them again; whatever changed since is done again.",
    )
    tuning.add_argument(
        "--no-llm-cache",
        action="store_true",
        help="Never read or write the saved Claude answers (run_state/llm/).",
    )
    args = parser.parse_args()

    settings = get_settings()
    category = old_option(args.vertical) if args.vertical else args.category
    if category:
        settings = category_settings(settings, category)
    resumed = {}
    if args.resume:
        import dataclasses
        import json

        from asics_agent import clean_run

        folder = args.resume.resolve()
        if (folder / clean_run.EVAL_RUN_FILE).exists():
            resumed = json.loads((folder / clean_run.EVAL_RUN_FILE).read_text(encoding="utf-8"))
            settings = clean_run.clean_settings(settings, folder)
        else:
            settings = dataclasses.replace(settings, outputs_dir=folder)
    services = default_services(settings)
    register, register_issues = load_register(services.settings.city_register)
    if args.all_cities:
        cities = {slug: c.name for slug, c in register.items()}
    else:
        cities = {
            slugify(name): register[slugify(name)].name if slugify(name) in register else name
            for name in args.city
        }
    if args.base_workbook and len(cities) > 1:
        sys.exit("--base-workbook can only be used with a single city.")

    parastatals = None
    if args.parastatal:
        wanted = {p.upper() for p in args.parastatal}
        parastatals = {}
        for slug in list(cities):
            ids = [p.id for p in register[slug].parastatals] if slug in register else []
            if ids and not wanted & set(ids):
                del cities[slug]  # none of the requested parastatals are in this city
            else:
                parastatals[slug] = sorted(wanted & set(ids)) or None
    if not cities:
        sys.exit("No cities to run. Check the names against the city register.")

    inputs = {
        "base_workbook": args.base_workbook,
        "only_pillars": args.pillar,
        "only_questions": [q.strip() for q in args.questions.split(",")]
        if args.questions
        else None,
        "auto_approve": args.auto_approve,
        "skip_research": args.checks_only,
        "llm_bank_review": args.llm_bank_review,
    }
    batch = BatchRun(
        services,
        cities,
        inputs,
        parastatals,
        label=f"{len(cities)} cities" if len(cities) > 1 else next(iter(cities.values())),
        step=args.step,
        options=RunOptions(
            model=args.model,
            effort=args.effort,
            web_search_max_uses=args.web_searches,
            max_tool_calls=args.max_tool_calls,
            full_refresh=args.full_refresh,
            ignore_team_links=args.ignore_team_links or bool(resumed.get("ignore_team_links")),
            resume=bool(args.resume),
            no_llm_cache=args.no_llm_cache,
            deep_crawl=True if (args.deep_crawl or resumed.get("deep_crawl")) else None,
            site_decisions=True if args.decision_tool else None,
        ),
    )
    from asics_agent.crawl.page_decisions import DecisionSetupError

    try:
        batch.start()
    except DecisionSetupError as e:
        sys.exit(str(e))
    printed: dict[str, int] = {}

    def follow(until: set[str]) -> None:
        while batch.status not in until:
            for slug, run in batch.runs.items():
                for line in run.log[printed.get(slug, 0) :]:
                    print(f"[{run.label}] {line}")
                printed[slug] = len(run.log)
            time.sleep(0.5)

    follow({"waiting_for_review", "finished", "failed"})
    if batch.status == "waiting_for_review":
        decisions = {}
        for slug, review in batch.reviews.items():
            print(f"\n##### {batch.runs[slug].label} #####")
            decisions[slug] = review_scope(review)
        batch.submit_review(decisions)
        follow({"finished", "failed"})

    for run in batch.runs.values():
        print("\n" + "=" * 70 + f"\n{run.label}: {city_outcome(run)}")
        print(headline(run.answers, run.issues))
        for status, count, meaning in answer_summary(run.answers):
            print(f"  {count:>4}  {status}: {meaning}")
        for issue in team_issues(run.issues):
            print(f"  [{severity_label(issue.severity)}] {issue.message}")
        if args.verbose:
            for issue in run.issues:
                print(
                    f"  {issue.severity:<7} {issue.phase:<18} {issue.ref or '':<20} {issue.message}"
                )
    if batch.error:
        print(f"\nProblem: {batch.error}")
    print()
    for run in batch.runs.values():
        if workbook := (run.result or {}).get("output_workbook"):
            print(f"{run.label}: {workbook}")
    if batch.summary_path and len(batch.runs) > 1:
        print(f"Index of all cities: {batch.summary_path}")
    if METER.by_model:  # the run's cost record is saved in outputs/_app/usage/ (Costs page)
        print("\nAI usage and cost:")
        for line in METER.lines():
            print(f"  {line}")


if __name__ == "__main__":
    main()
