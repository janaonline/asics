"""ASICS Parastatal Assessment: the app for the research team.

Start it by double-clicking "Start ASICS.command" (Mac) or "Start ASICS.bat" (Windows),
or run:  uv run streamlit run app.py
"""

import io
import os
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import decision_panel
import outcome_panel
import ui
from asics_agent import clean_run, costs, cutoff, review_websites
from asics_agent.applicability import applies_to
from asics_agent.categories import category_settings, load_bank, load_categories
from asics_agent.cities import load_register
from asics_agent.config import get_settings
from asics_agent.legacy_names import OLD_OUTPUT_FOLDER, canonical_category, read_app_file
from asics_agent.links.accessibility import make_http_client
from asics_agent.outputs_index import app_dir, refresh_index
from asics_agent.plan import PlanRun
from asics_agent.practice import PRACTICE_NOTE, fake_http, practice_services
from asics_agent.recheck import recheck_workbook, summary_text
from asics_agent.reporting import (
    STATUS_HELP,
    VERIFICATION_HELP,
    answer_summary,
    headline,
    review_flags,
    severity_label,
    team_issues,
)
from asics_agent.run_options import RunOptions
from asics_agent.runner import BatchRun, PipelineRun
from asics_agent.services import ALLOWED_MODELS, default_services
from asics_agent.sources_workbook import (
    read_sources_workbook,
    sources_path,
    team_rows_text,
    workspace_for,
)
from asics_agent.workbook import answers_files, answers_patterns, city_outcome, coverage_counts
from ui import (
    answer_mode_badge,
    confirm_cost,
    header,
    setup_page_chrome,
    sidebar_footer,
    step_card,
)

st.set_page_config(
    page_title="ASICS · Janaagraha", page_icon=":material/fact_check:", layout="wide"
)
setup_page_chrome()
BASE_SETTINGS = get_settings()


def _remember(name: str, value: str) -> None:
    try:
        (app_dir(BASE_SETTINGS) / name).write_text(value)
    except OSError:
        pass


def _remembered(name: str) -> str:
    try:
        return read_app_file(app_dir(BASE_SETTINGS), name)
    except OSError:
        return ""


def _set_choice(key: str, widget_key: str) -> None:
    """A city or category picker changed: it becomes the choice on every page."""
    st.session_state[key] = st.session_state[widget_key]
    _remember(f"last_{key}", st.session_state[key])
    if key == "city":
        _preselect_city(st.session_state["city"])


def _preselect_city(slug: str) -> None:
    """The chosen city is what the run pages start with (Steps 1-3, Run steps, City files)."""
    configs, _ = load_register(BASE_SETTINGS.city_register)
    if slug not in configs:
        return
    name = configs[slug].name
    for page in ("step1", "step2", "plan"):
        st.session_state[f"preselect-{page}"] = [slug]
    st.session_state["preselect-step3"] = [name]
    st.session_state["view-city"] = workspace_for(BASE_SETTINGS.outputs_dir, name).name


def category_names() -> list[str]:
    """ULG first, then the others (agent_setup/categories/)."""
    found, _ = load_categories(BASE_SETTINGS.agent_setup_dir)
    return sorted(found, key=lambda n: (n != "ulg", n)) or [BASE_SETTINGS.category]


CATEGORY_TITLES = {n: c.title for n, c in load_categories(BASE_SETTINGS.agent_setup_dir)[0].items()}


def city_choice() -> str | None:
    """The city the team is working on (sidebar). Chosen first, then the category."""
    configs, _ = load_register(BASE_SETTINGS.city_register)
    if not configs:
        return None
    slugs = list(configs)
    if (picked := st.session_state.pop("city-next", None)) in slugs:  # chosen on Home
        st.session_state["city"] = picked
        _remember("last_city", picked)
        _preselect_city(picked)
    if st.session_state.get("city") not in slugs:
        last = _remembered("last_city")
        st.session_state["city"] = last if last in slugs else slugs[0]
        _preselect_city(st.session_state["city"])
    city = st.session_state["city"]
    st.sidebar.selectbox(
        "City",
        slugs,
        index=slugs.index(city),
        key=f"sidebar-city-{city}",
        format_func=lambda s: configs[s].name,
        help="Choose the city first, then the category. The run pages start with this city.",
        on_change=_set_choice,
        args=("city", f"sidebar-city-{city}"),
    )
    return city


def category_choice() -> str:
    """The category the team is working on (sidebar). Every page and run uses its settings."""
    names = category_names()
    if st.session_state.get("category") not in names:
        last = canonical_category(_remembered("last_category"))
        default = BASE_SETTINGS.category if BASE_SETTINGS.category in names else names[0]
        st.session_state["category"] = last if last in names else default
    category = st.session_state["category"]
    st.sidebar.selectbox(
        "Category",
        names,
        index=names.index(category),
        key=f"sidebar-category-{category}",
        format_func=lambda n: CATEGORY_TITLES.get(n, n.title()),
        help="ULG: each question is answered once per city. Parastatal: each applicable question "
        "is answered for every parastatal in the city. Each category has its own question bank, "
        "agents, city folders and scoring workbook (agent_setup/categories/). Steps 1, 2 and 3 "
        "work the same for both.",
        on_change=_set_choice,
        args=("category", f"sidebar-category-{category}"),
    )
    return category


def category_picker(page: str) -> None:
    """The category on a run page, after the cities: the same choice as the sidebar's."""
    names = category_names()
    key = f"{page}-category-{settings.category}"
    st.radio(
        "Category",
        names,
        index=names.index(settings.category),
        key=key,
        horizontal=True,
        format_func=lambda n: CATEGORY_TITLES.get(n, n.title()),
        on_change=_set_choice,
        args=("category", key),
    )


CATEGORY_NOTES = {
    "ulg": "Each ULG question is answered once per city.",
    "parastatal": "Each applicable question is answered separately for every parastatal in this "
    "city. The parastatals can differ between cities.",
}


def category_note(unit: str) -> str:
    return CATEGORY_NOTES.get(unit, "")


city_choice()
settings = category_settings(BASE_SETTINGS, category_choice())
if not st.session_state.get("index-written"):  # outputs/START_HERE.xlsx, once per visit
    refresh_index(BASE_SETTINGS)
    st.session_state["index-written"] = True
ui.CATEGORY = settings.category_title

MODES = {
    "real": "Real run: researches the web with Claude (uses the internet, costs money)",
    "practice": "Practice run: sample data, free. Good for learning the app",
    "checks": "Checks only: free. Checks the question bank and shows which questions apply",
}
OUTCOME_ICON = {"Done": ":material/check_circle:", "Stopped": ":material/pause_circle:"}


@st.cache_resource
def run_store() -> dict:
    """Runs live here so they keep going if the page is refreshed."""
    return {"current": None}


@st.cache_data
def _question_bank(category: str, path: str, mtime: float):
    questions, _ = load_bank(settings)
    return questions


def question_bank():
    """The question bank of the category being worked on."""
    path = settings.question_bank
    return _question_bank(
        settings.category, str(path), path.stat().st_mtime if path.exists() else 0
    )


def register(path: Path | None = None):
    """Read the city register fresh each time, so the team's edits show up straight away."""
    return load_register(path or settings.city_register)


def zip_folder(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in folder.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(folder.parent))
    return buffer.getvalue()


def show_issue(issue) -> None:
    box = {"error": st.error, "warning": st.warning, "info": st.info}[issue.severity]
    about = f" · {issue.ref}" if issue.ref and not issue.message.startswith(issue.ref) else ""
    box(f"**{severity_label(issue.severity)}**{about}: {issue.message}")


def open_file(path: Path) -> None:
    """Open a file in its usual program (e.g. Excel) on this computer."""
    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    elif sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606 (Windows only)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def count_questions(city, parastatal_ids, pillars, wanted) -> int:
    return sum(
        1
        for p in city.parastatals
        if p.id in parastatal_ids
        for q in question_bank().values()
        if q.pillar in pillars
        and not q.is_rollup
        and applies_to(q, p) is not False
        and (not wanted or q.id in wanted or q.raw_id in wanted or q.parent_id in wanted)
    )


# ---------------------------------------------------------------------------------------
# Start a run
# ---------------------------------------------------------------------------------------


def city_sources(settings_, city) -> tuple[Path, list, list] | None:
    """(path, parastatals, citations) of a city's Sources workbook, if it exists."""
    workspace = workspace_for(settings_.outputs_dir, city.name)
    path = sources_path(workspace, city.name)
    if not path.exists():
        return None
    parastatals, citations, _ = read_sources_workbook(path, workspace / "evidence")
    return path, parastatals, citations


START_HEADERS = {
    "sources": (
        "Find parastatals and sources",
        "Step 1",
        "The agent finds each city's "
        "parastatals, checks their websites and builds the Citation Sheet. You review "
        "the parastatals before any sources are researched.",
    ),
    "answers": (
        "Answer questions",
        "Step 2",
        "Answers every applicable question using only "
        "the reviewed Citation Sheet, citing the row it relies on.",
    ),
    "checks": (
        "Question bank check",
        "Settings",
        "A free check of the question bank and the city register. No web research.",
    ),
}


def plan_page():
    """Run several categories and steps for several cities in one go."""
    header(
        "Run steps",
        "Choose the cities, then the categories and steps. Each step runs for every chosen "
        "category, in order: find sources, then answer, then score.",
        "Assess",
    )
    current = run_store()["current"]
    if current and current.status in BUSY:
        st.info("A run is already in progress.", icon=":material/hourglass_top:")
        if st.button("Go to the current run", type="primary"):
            st.switch_page(PAGES["run"])
        return
    found, _ = load_categories(BASE_SETTINGS.agent_setup_dir)
    practice = st.checkbox(
        "Practice with sample data (free, takes about a minute)",
        help="Uses two made-up cities and one question per category, with a scripted AI.",
        key="plan-practice",
    )
    if practice:
        configs, _ = register(practice_services(BASE_SETTINGS).settings.city_register)
    else:
        configs, _ = register(BASE_SETTINGS.city_register)
    if not configs:
        st.error("No cities are ready. Open **City register** to add one.")
        return
    preselect = [c for c in st.session_state.get("preselect-plan", []) if c in configs]
    cities = st.multiselect(
        "Cities",
        list(configs),
        default=list(configs) if practice else preselect or list(configs)[:1],
        format_func=lambda c: configs[c].name,
        key=f"plan-cities-{practice}",
    )
    names = category_names()
    categories = st.multiselect(
        "Categories",
        names,
        default=names,
        format_func=lambda n: found[n].title if n in found else n.title(),
        help="Each category has its own question bank, agents and scoring workbook "
        "(agent_setup/categories/).",
        key="plan-categories",
    )
    for name in categories:
        if name in found:
            st.caption(f"**{found[name].title}:** {category_note(found[name].unit)}")
            rule = cutoff.rule_from(category_settings(BASE_SETTINGS, name))
            if rule is not None:
                st.caption(cutoff.describe(rule))
    steps = (
        st.pills(
            "Steps",
            [1, 2, 3],
            selection_mode="multi",
            default=[1, 2, 3],
            format_func=lambda n: f"{n} · {STEP_LABELS[n]}",
            key="plan-steps",
        )
        or []
    )
    with st.expander("Review and options", expanded=1 in steps and 2 in steps):
        pause = st.toggle(
            "Pause after Step 1 so the team can review the Sources workbooks (recommended)",
            value=not practice,
            disabled=not (1 in steps and 2 in steps),
            help="Answers use only the reviewed Citation Sheet. Pausing lets the team untick "
            "unsuitable sources and add known ones before anything is answered.",
        )
        review_parastatals = st.toggle(
            "In Step 1, pause to review the parastatals found before researching their sources",
            value=True,
            help="Applies to categories that discover agencies (Parastatal).",
        )
        full_refresh = st.toggle(
            "In Step 1, search everything again (full refresh)",
            value=False,
            help="Off (cheaper): a city that already has a Sources workbook keeps its agencies, "
            "websites and verified sources, and only questions with no verified source are "
            "searched. On: search again for agencies and every question.",
        )
        deep_crawl = st.toggle(
            "In Step 1, also crawl each confirmed website deeply",
            value=False,
            help="Slower and costs more: after the menu pass, the site crawl reads child links and "
            "documents (PDF, Excel, Word) and the best pages become Citation Sheet rows (up to 40 "
            "per agency, one source-assessor call each, about $0.03 per page). Only a confirmed "
            "website is crawled. Scanned PDFs are never sent for model reading.",
        )
        site_decisions, decision_problems = decision_panel.render(
            BASE_SETTINGS, deep_on=deep_crawl, agencies=len(cities), prefix="plan"
        )
    stage_count = len(categories) * len(steps)
    gaps = []
    if 2 in steps and 1 not in steps:
        gaps.append("Step 2 needs each city's Sources workbook from Step 1.")
    if 3 in steps and 2 not in steps:
        gaps.append("Step 3 only scores cities whose Step 2 is up to date.")
    for gap in gaps:
        st.caption(f"ℹ️ {gap} Cities that aren't ready are listed, not forced through.")
    if categories and cities and steps:
        titles = ", ".join(found[c].title for c in categories)
        st.markdown(
            f"**{stage_count} stage(s)**: Steps {', '.join(map(str, sorted(steps)))} for "
            f"{titles}, in **{len(cities)} city(ies)**."
        )
    blocked = not (categories and cities and steps) or (bool(decision_problems) and not practice and 1 in steps)
    if not practice and not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
        st.error(
            "This needs an Anthropic API key. Ask your developer to add it to the .env "
            "file, then restart the app.",
            icon=":material/key_off:",
        )
        blocked = True
    elif not practice:
        st.caption(
            "Real runs cost money and take time: each city and category is researched one "
            "after another. You can leave this page and come back while the black window "
            "stays open."
        )

    def start():
        run_store()["current"] = PlanRun(
            BASE_SETTINGS,
            categories,
            {c: configs[c].name for c in cities},
            sorted(steps),
            practice=practice,
            review_parastatals=review_parastatals,
            pause_after_sources=pause,
            options=RunOptions(
                full_refresh=full_refresh,
                deep_crawl=True if deep_crawl else None,
                site_decisions=site_decisions if deep_crawl else None,
            ),
        ).start()
        st.switch_page(PAGES["run"])

    if st.button("Start", type="primary", icon=":material/play_arrow:", disabled=blocked):
        if practice:
            start()
        else:
            confirm_cost(
                plan_estimate(categories, [configs[c] for c in cities], steps, deep_crawl, site_decisions), start
            )


def plan_estimate(categories: list[str], cities: list, steps, deep_crawl=None, decisions=None) -> "costs.Estimate":
    """What a Run steps run will probably cost: each category's steps for every city."""
    parts = []
    for name in categories:
        vs = category_settings(BASE_SETTINGS, name)
        questions, _ = load_bank(vs)
        units = sum(len(costs.city_units(vs, city)) for city in cities)
        answers = sum(costs.planned_answers(vs, city, questions) for city in cities)
        for step in sorted(steps):
            parts.append(
                costs.estimate(
                    vs, step, units if step == 1 else answers, True if deep_crawl else None, True if decisions else None
                )
            )
    return costs.combine(parts)


STEP_LABELS = {1: "Find sources", 2: "Answer questions", 3: "Score"}
BUSY = {"running", "waiting_for_review", "waiting_for_sources"}


def step1_page():
    start_page("sources")


def step2_page():
    answer_mode_badge(settings)
    start_page("answers")


def checks_page():
    start_page("checks")


STEP1_CARDS = {  # what Step 1 does, by unit
    "parastatal": "Finds each city's parastatals and builds the Citation Sheet. "
    "Your team then reviews it in the city's Sources workbook.",
    "ulg": "Profiles each city's ULG (its Act and official website) and builds the Citation "
    "Sheet. Your team then reviews it in the city's Sources workbook.",
}


def start_page(action: str):
    title, kicker, lede = START_HEADERS[action]
    if action == "sources" and settings.unit == "ulg":
        title = "Find sources"
        lede = (
            f"{settings.category_title} assesses the city's urban local government itself. The "
            "agent checks its official website and builds the Citation Sheet from the state's "
            "Acts, the city's plans and other official sources."
        )
    header(title, f"{lede} {category_note(settings.unit)}", kicker)
    current = run_store()["current"]
    if current and current.status in BUSY:
        st.info("A run is already in progress.", icon=":material/hourglass_top:")
        if st.button("Go to the current run", type="primary"):
            st.switch_page(PAGES["run"])
        return

    practice = st.checkbox(
        "Practice with sample data (free, takes seconds)",
        value=False,
        help="Uses two made-up cities and question UPD 1, so you can see "
        "every step, including the review, without cost.",
    )
    # A short pause per step makes practice runs look like real ones (progress, review).
    services = practice_services(settings, delay=1.5) if practice else None
    run_settings = services.settings if services else settings
    configs, register_issues = register(run_settings.city_register)
    questions = question_bank()
    must_fix = [i for i in register_issues if i.severity == "error"]
    if must_fix and not practice:
        st.warning(
            f"The city register has {len(must_fix)} problem(s). See **City register**.",
            icon=":material/warning:",
        )
    if not configs:
        st.error("No cities are ready. Open **City register** to add one.")
        return

    step = "answers" if action == "answers" else "sources"
    chosen_cities = st.multiselect(
        "Cities",
        list(configs),
        # A city chosen on Home is preselected; otherwise the first city.
        default=list(configs)[:2]
        if practice
        else [
            c
            for c in st.session_state.get(
                f"preselect-{'step1' if step == 'sources' else 'step2'}", list(configs)[:1]
            )
            if c in configs
        ],
        format_func=lambda c: configs[c].name,
    )
    category_picker(action)  # the category comes after the cities
    chosen: dict[str, list[str] | None] = {}
    blocked_cities = []
    if step == "sources" and action != "checks" and settings.unit == "parastatal":
        st.caption(
            "The register's list of parastatals is only a starting point; the agent finds the rest."
        )
    if action == "answers":
        for slug in chosen_cities:
            found = city_sources(run_settings, configs[slug])
            if found is None:
                st.error(
                    f"{configs[slug].name} has no Sources workbook yet. Run Step 1 for it first.",
                    icon=":material/block:",
                )
                blocked_cities.append(slug)
                continue
            path, parastatals, citations = found
            included = [p for p in parastatals if p.include]
            usable = sum(
                c.use_for_answers and c.verification_status == "Verified" for c in citations
            )
            names = {p.id: f"{p.name} ({p.id})" for p in included}
            ulg = run_settings.unit == "ulg"  # one ULG per city: nothing to choose between
            with st.expander(
                f"{configs[slug].name}: {'' if ulg else f'{len(included)} parastatal(s), '}"
                f"{usable} citation(s) ready to use"
            ):
                st.caption(
                    f"Sources workbook last saved "
                    f"{datetime.fromtimestamp(path.stat().st_mtime):%d %b %Y %H:%M}"
                )
                chosen[slug] = (
                    list(names)
                    if ulg
                    else st.multiselect(
                        "Parastatals to answer",
                        list(names),
                        default=list(names),
                        format_func=names.get,
                        key=f"p-{slug}",
                    )
                )
    if practice:
        chosen_pillars, only = ["UPD"], "UPD 1"
    else:
        pillars = {q.pillar: q.pillar_name for q in questions.values()}
        chosen_pillars = st.multiselect(
            "Sections of the question bank",
            list(pillars),
            default=list(pillars),
            format_func=lambda c: pillars.get(c) or c,
        )
        only = ""
    upload = None
    ignore_team = False
    if not practice and action != "checks":
        with st.expander("More options"):
            only = st.text_input(
                "Only these questions (optional)",
                placeholder="e.g. UPD 1, DPG 5a",
                help="A main question (e.g. UPD 1) includes its sub-questions.",
            )
            one_city = len(chosen_cities) == 1
            if step == "sources":
                ignore_team = st.checkbox(
                    "Clean test run: ignore the team's links and saved copies",
                    disabled=not one_city,
                    help="For measuring only. Step 1 does not read the city's existing Sources "
                    "workbook (team rows, human-verified rows, shared laws) or evidence/manual, and "
                    "starts with its own empty cache. One folder per city, so choose one city.",
                ) and one_city
                st.caption("saved separately in outputs/_eval_runs; your real workbooks are not touched.")
            if one_city:
                label = (
                    "Previous workbook whose Citation Sheet links to re-check (optional)"
                    if step == "sources"
                    else "Workbook to write the answers into (optional)"
                )
                upload = st.file_uploader(label, type=["xlsx"], disabled=ignore_team)
                if ignore_team:
                    st.caption("Not used in a clean test run: it starts from nothing.")
            else:
                st.caption("A previous workbook can only be added when one city is chosen.")

    options = RunOptions()
    site_decisions, decision_problems = None, []
    if not practice and action != "checks":
        with st.expander("Advanced options (for this run only)"):
            st.caption("Leave these empty to use each agent's own settings (Agent setup).")
            finder = settings.find_sources_max_uses
            st.caption(
                "Source-finding calls (Step 1) use "
                + (
                    f"{finder} web searches (ASICS_FIND_SOURCES_MAX_USES in .env)"
                    if finder
                    else "their agent's own limit (ASICS_FIND_SOURCES_MAX_USES is not set)"
                )
                + ". A number below overrides every agent, including those."
            )
            model = st.selectbox(
                "Claude model for every agent (Sonnet 5.5 at most)",
                ["(agents' own)", *ALLOWED_MODELS],
            )
            effort = st.selectbox(
                "Effort for every agent", ["(agents' own)", "low", "medium", "high", "xhigh", "max"]
            )
            searches = st.number_input(
                "Web searches per research call (0 = agents' own)",
                min_value=0,
                max_value=30,
                value=0,
            )
            refresh = action == "sources" and st.checkbox(
                "Full refresh (search everything again)",
                help="By default a repeat Step 1 run keeps the agencies, websites and verified "
                "sources already in the city's Sources workbook, and searches only for "
                "questions that have no verified source. That costs much less. Tick this to "
                "search again for everything.",
            )
            deep = action == "sources" and st.checkbox(
                "Also crawl each confirmed website deeply",
                help="Slower and costs more: after the menu pass, the site crawl reads child links and "
                "documents (PDF, Excel, Word) and the best pages become Citation Sheet rows (up to 40 "
                "per agency, one source-assessor call each, about $0.03 per page). Only a confirmed "
                "website is crawled. Scanned PDFs are never sent for model reading.",
            )
            site_decisions, decision_problems = (None, [])
            if action == "sources":
                site_decisions, decision_problems = decision_panel.render(
                    run_settings, deep_on=bool(deep), agencies=len(chosen_cities), prefix="step1"
                )
            options = RunOptions(
                model=None if model.startswith("(") else model,
                effort=None if effort.startswith("(") else effort,
                web_search_max_uses=int(searches) or None,
                full_refresh=refresh,
                ignore_team_links=ignore_team,
                deep_crawl=True if deep else None,
                site_decisions=site_decisions if deep else None,
            )
    if ignore_team:
        st.info(clean_run.combination_text(options), icon=":material/science:")
    wanted = {w.strip() for w in only.split(",") if w.strip()} if only else set()
    runnable = [c for c in chosen_cities if c not in blocked_cities]
    if action == "answers":
        total = 0
        for slug in runnable:
            parastatals = [
                p
                for p in city_sources(run_settings, configs[slug])[1]
                if p.id in (chosen.get(slug) or [])
            ]
            city = configs[slug].model_copy(update={"parastatals": parastatals})
            total += count_questions(city, [p.id for p in parastatals], chosen_pillars, wanted)
        st.markdown(
            f"**{total} questions** will be answered in **{len(runnable)} city(ies)**, "
            "using only their Citation Sheets."
        )
    elif action == "sources":
        st.markdown(f"Sources will be researched for **{len(runnable)} city(ies)**.")

    blocked = not runnable or not chosen_pillars or (bool(decision_problems) and not practice)
    needs_key = action != "checks" and not practice
    if needs_key and not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
        st.error(
            "This needs an Anthropic API key. Ask your developer to add it to the .env "
            "file, then restart the app.",
            icon=":material/key_off:",
        )
        blocked = True
    elif needs_key:
        st.caption(
            "Real runs cost money and take time; cities are done one after another. You "
            "can leave this page and come back while the black window stays open."
        )

    def start():
        base = None
        if upload is not None:
            uploads = app_dir(settings) / "uploads"
            uploads.mkdir(parents=True, exist_ok=True)
            base = uploads / f"{datetime.now():%Y%m%d-%H%M%S}-{upload.name}"
            base.write_bytes(upload.getvalue())
        inputs = {
            "only_pillars": chosen_pillars,
            "only_questions": sorted(wanted) or None,
            "base_workbook": str(base) if base else None,
            "skip_research": action == "checks",
        }
        kind = {"sources": "Step 1: Sources", "answers": "Step 2: Answers", "checks": "Checks"}[
            action
        ]
        where = configs[runnable[0]].name if len(runnable) == 1 else f"{len(runnable)} cities"
        run_services = services
        if ignore_team:  # a clean test run: its own folder, never the real outputs
            _, clean_settings = clean_run.prepare(run_settings, configs[runnable[0]].name, options)
            run_services = default_services(clean_settings)
        run_store()["current"] = BatchRun(
            run_services or default_services(settings),
            {c: configs[c].name for c in runnable},
            inputs,
            {c: chosen.get(c) for c in runnable}
            if action == "answers"
            else {  # a clean run keeps to the register's agencies: the agency search adds no others
                c: [p.id for p in configs[c].parastatals if p.include] or None for c in runnable
            }
            if ignore_team
            else None,
            label=f"{'Practice · ' if practice else ''}{'Clean test run · ' if ignore_team else ''}{kind} · {where}",
            step=step,
            options=options,
        ).start()
        st.switch_page(PAGES["run"])

    if st.button(
        {"sources": "Start Step 1", "answers": "Start Step 2", "checks": "Run the check"}[action],
        type="primary",
        disabled=blocked,
        icon=":material/play_arrow:",
    ):
        if practice or action == "checks":  # free
            start()
        elif action == "sources":
            # A clean run starts from nothing: count the city as new (the rate still comes from past runs).
            count_in = clean_run.estimate_settings(run_settings) if ignore_team else run_settings
            units = sum(len(costs.city_units(count_in, configs[c])) for c in runnable)
            confirm_cost(
                costs.estimate(run_settings, 1, units, True if deep else None, True if site_decisions else None), start, "Step 1"
            )
        else:
            confirm_cost(costs.estimate(run_settings, 2, total), start, "Step 2")


# ---------------------------------------------------------------------------------------
# Current run
# ---------------------------------------------------------------------------------------
STAGE_ICON = {
    "waiting": "⚪ Waiting",
    "running": "🔵 Running",
    "needs_review": "🟠 Needs you",
    "done": "🟢 Done",
    "partial": "🟠 Finished with problems",
    "failed": "🔴 Stopped",
    "skipped": "⚪ Nothing to do",
}


def plan_view(plan: PlanRun) -> None:
    header(plan.label, f"Started {plan.started:%d %b %Y, %H:%M}", "Current run")
    batch = plan.batch
    reviewing = batch is not None and batch.status == "waiting_for_review"
    if reviewing or plan.status not in {"running", "waiting_for_review"}:
        plan_stages(plan)  # while it runs, the live part below shows them
    if plan.status == "waiting_for_sources":
        st.warning(
            "**Step 1 is done. Review the Sources workbooks before anything is answered.** "
            "Open each city in **City files** (choose its category in the sidebar), check the "
            "parastatals and the Citation Sheet, add sources you know, save and close the "
            "workbook. Then continue.",
            icon=":material/front_hand:",
        )
        if st.button("Continue to Step 2", type="primary", icon=":material/play_arrow:"):
            plan.continue_after_review()
            st.rerun()
        return
    batch = plan.batch
    if batch is not None and batch.status == "waiting_for_review":
        review_panel(batch)
    elif plan.status in {"running", "waiting_for_review"}:  # just continued: catching up
        plan_progress(plan)
    elif plan.status == "failed":
        st.error(plan.error, icon=":material/error:")
    else:
        plan_results(plan)


def plan_stages(plan: PlanRun) -> None:
    rows = []
    for stage in plan.stages:
        note = stage.note
        if stage.status == "running" and stage.step == 3 and stage.progress[1]:
            note = f"{stage.progress[0]} of {stage.progress[1]} rows scored"
        rows.append((stage.title, STAGE_ICON[stage.status], note))
    st.dataframe(
        pd.DataFrame(rows, columns=["Stage", "Status", "Outcome"]),
        hide_index=True,
        width="stretch",
    )


@st.fragment(run_every=2)
def plan_progress(plan: PlanRun) -> None:
    batch = plan.batch
    if plan.status not in {"running", "waiting_for_review"} or (
        batch is not None and batch.status == "waiting_for_review"
    ):
        st.rerun()  # redraw the whole page: a review, the pause, or the end
    plan_stages(plan)
    stage = plan.current
    if stage is None:
        st.caption("Moving to the next stage…")
        return
    st.markdown(f"#### Now: {stage.title}")
    if stage.batch is not None:
        live_progress(stage.batch)
    else:
        done, total = stage.progress
        st.progress(
            done / total if total else 0.0,
            text=f"{done} of {total} rows scored" if total else "Preparing…",
        )


STAGE_NEXT = {
    1: [
        "Open each city's Sources workbook: check the parastatals and the Citation Sheet, "
        "untick anything unsuitable, add sources you know, save and close it.",
        "Then run Step 2 (or continue the run).",
    ],
    2: [
        "Open each answers workbook: start with Needs Attention, check answers against their "
        "Citation ID and quote, and use the Reviewer Decision column.",
        "Then run Step 3 to score the answers.",
    ],
}


def stage_report(stage):
    """A stage's outcome in the same shape as a Step 3 report: files, problems, what next."""
    import scoring_page

    if stage.report is not None:
        return stage.report
    report = scoring_page.workflow.StepReport(stage.title)
    if stage.batch is None:
        return report
    kind = "Sources workbook" if stage.step == 1 else "answers workbook"
    for run in stage.batch.runs.values():
        report.done.append(f"{run.label}: {city_outcome(run)}")
        if stage.step == 1 and (run.result or {}).get("final_sources") is not None:
            report.done.append(f"{run.label}: {team_rows_text(run.result['final_sources'])}")
        workbook = (run.result or {}).get("output_workbook")
        if workbook and Path(workbook).exists():
            report.add_file(Path(workbook), f"{run.label}'s {kind}.")
        report.problems += [
            f"{run.label}: {i.message}" for i in team_issues(run.issues) if i.severity != "info"
        ]
    if report.files:
        report.next_steps = list(STAGE_NEXT[stage.step])
    return report


def plan_results(plan: PlanRun) -> None:
    import scoring_page

    problems = [(s.title, s.note) for s in plan.stages if s.status in {"failed", "partial"}]
    done = sum(s.status in {"done", "skipped"} for s in plan.stages)
    if problems:
        outcome_panel.show_banner(done, len(plan.stages), problems, noun="stage(s)")
    else:
        st.success(
            "Finished. Each stage's files and what to do next are below.",
            icon=":material/check_circle:",
        )
    for i, stage in enumerate(plan.stages):
        if stage.status in {"failed", "partial"} and stage.batch is not None:
            for slug, run in stage.batch.runs.items():
                if outcome_panel.is_problem(city_outcome(run)):
                    outcome_panel.build_button(run.workspace_dir(), f"plan-{plan.id}-{i}-{slug}")
    if plan.practice:
        st.warning(PRACTICE_NOTE, icon=":material/school:")
    else:
        run_cost(costs.group_total(settings, plan.id))
    last = len(plan.stages) - 1
    for i, stage in enumerate(plan.stages):
        with st.expander(f"{stage.title} · {STAGE_ICON[stage.status]}", expanded=i == last):
            scoring_page.show_report(stage_report(stage), open_file, key=f"plan-{plan.id}-{i}")
    row = st.container(horizontal=True)
    row.page_link(PAGES["files"], label="City files", icon=":material/folder_open:")
    row.page_link(PAGES["scores"], label="Scores", icon=":material/leaderboard:")
    if row.button("Start another run", icon=":material/add:"):
        st.switch_page(PAGES["plan"])


def run_page():
    current = run_store()["current"]
    if isinstance(current, PlanRun):
        plan_view(current)
        return
    batch: BatchRun | None = current
    if batch is None:
        header("Current run", "Nothing is running. Start Step 1, 2 or 3.", "Assess")
        st.page_link(
            PAGES["step1"],
            label="Go to Step 1: Find parastatals and sources",
            icon=":material/arrow_forward:",
        )
        return
    header(batch.label, f"Started {batch.started:%d %b %Y, %H:%M}", "Current run")

    if batch.status == "running":
        live_progress(batch)
    elif batch.status == "waiting_for_review":
        review_panel(batch)
    elif batch.status == "failed":
        st.error(batch.error, icon=":material/error:")
    else:
        results_panel(batch)


def city_state(batch: BatchRun, slug: str, run: PipelineRun) -> str:
    if slug == batch.current:
        return "Working on it now"
    if run.status == "waiting_for_review":
        return "Parastatals found; waiting for the review"
    if run.status in {"finished", "failed"}:
        return city_outcome(run)
    return "Waiting its turn"


def ago(when: datetime) -> str:
    minutes = int((datetime.now() - when).total_seconds() // 60)
    return "just now" if minutes < 1 else f"{minutes} min ago"


@st.fragment(run_every=2)
def live_progress(batch: BatchRun):
    if batch.status != "running":
        st.rerun()  # redraw the whole page for the next step
    run = batch.runs.get(batch.current) if batch.current else None
    elapsed = int((datetime.now() - batch.started).total_seconds() // 60)
    st.info(
        f"**Working, nothing for you to do right now.** Running for {elapsed} min"
        + (f"; last activity {ago(run.last_event)}." if run else ".")
        + " You can leave this page and come back; keep the black window open.",
        icon=":material/hourglass_top:",
    )
    if len(batch.runs) > 1:
        st.table(
            pd.DataFrame(
                [(r.label, city_state(batch, s, r)) for s, r in batch.runs.items()],
                columns=["City", "Progress"],
            ).set_index("City")
        )
    if run is None:
        return
    st.markdown(f"#### {run.label}")
    if run.links_total:
        st.progress(
            min(run.links_done / run.links_total, 1.0),
            "Citation Sheet: building"
            if run.ulg
            else f"Citation Sheet: {run.links_done} of {run.links_total} parastatals finished",
        )
    if run.answers_total:
        st.progress(
            min(run.answers_done / run.answers_total, 1.0),
            f"Questions: {run.answers_done} of {run.answers_total} answered",
        )
    if run.activity:
        st.markdown("**Right now**")
        st.table(
            pd.DataFrame(
                [(key, text, ago(when)) for key, (when, text) in run.activity.items()],
                columns=[run.unit_label, "What it is doing", "Updated"],
            ).set_index(run.unit_label)
        )
    with st.expander("What has happened so far", expanded=not run.activity):
        for line in run.log[-25:]:
            st.text(line)


BAND_ICON = {
    "Official": ":material/verified:",
    "Probably official": ":material/help:",
    "Not confirmed": ":material/gpp_bad:",
}


FLAG_BADGE = {
    "NEEDS REVIEW": ":orange-badge[NEEDS REVIEW]",
    "PRE-OPERATIONAL": ":blue-badge[PRE-OPERATIONAL]",
    "DOMAIN": ":gray-badge[DOMAIN]",
}


def website_choices(slug: str, parastatals: list[dict], include_city: bool, probe=None) -> dict:
    """The "Check these websites" group of the review screen: EVERY agency. A confirmed website is a
    read-only line ("Confirmed automatically, proof from page X"); a proposed or missing one has the reason, a
    "Website is correct" tick box and an address box. Each address with a website gets ONE free plain request
    ("Home page opens: yes / needs browser / no", kept per address for the session) and a warning when the
    site crawl could not start. Returns {agency id: {"website", "confirmed"}} for the ones a person changed
    (review_websites.py). `probe` is the home page check (tests give a fake one)."""
    if not parastatals:
        return {}
    probe = probe or review_websites.home_opens
    seen = st.session_state.setdefault("home_opens", {})

    def opens(url: str) -> str | None:
        url = (url or "").strip()
        if not url:
            return None
        if url not in seen:
            seen[url] = probe(url)
        return seen[url]

    def show(p: dict, address: str, confirmed: bool = False):
        state = opens(address)
        if state:
            st.caption(review_websites.opens_text(state))
        status = "confirmed" if confirmed else p.get("website_status")
        if warn := review_websites.crawl_warning(
            {**p, "official_website": address, "website_status": status}, state
        ):
            st.warning(warn, icon=":material/warning:")

    chosen = {}
    with st.container(border=True):
        st.markdown("#### Check these websites")
        st.caption(
            "Every agency is listed. A proposed website is not used for answers until it is "
            "confirmed: tick **Website is correct** to confirm one (your tick is the proof), "
            "or type the right address. It is saved in the Parastatals sheet and kept on the "
            "next run. The home page check is one plain page request; it costs nothing."
        )
        for p in parastatals:
            pid = p["id"]
            is_confirmed = not review_websites.needs_check(p)
            left, right = st.columns([3, 2])
            left.markdown(
                f"**{p['name']}** ({pid})  \n"
                + (review_websites.confirmed_line(p) if is_confirmed else review_websites.reason(p))
            )
            typed = right.text_input(
                "Website address",
                value=p.get("official_website") or "",
                key=f"site-url-{slug}-{pid}",
                disabled=not include_city,
                placeholder="https://...",
            )
            ticked = right.checkbox(
                "Website is correct",
                value=is_confirmed,
                key=f"site-ok-{slug}-{pid}",
                disabled=not include_city or not (typed or p.get("official_website")),
            )
            with right:
                show(p, typed or p.get("official_website") or "", confirmed=ticked)
            if one := review_websites.choice(p, typed, ticked):
                chosen[pid] = one
    return chosen


def review_panel(batch: BatchRun):
    reviews = batch.reviews
    listed = [p for r in reviews.values() for p in r.get("parastatals", [])]
    to_review = sum("NEEDS REVIEW" in review_flags(p) for p in listed)
    st.warning(
        f"**Action needed: the run is paused until you review the {len(listed)} parastatal(s) "
        "below.** Untick any you don't want researched, then press **Continue** (here or at "
        "the bottom). Unticked ones stay in the Sources workbook as Include? = No, so you can "
        "add them back later."
        + (
            f" **{to_review} are marked NEEDS REVIEW and start unticked:** read the reason "
            "and tick the ones you want researched."
            if to_review
            else ""
        ),
        icon=":material/front_hand:",
    )
    top_go = st.button(
        "Continue with the ticked parastatals",
        type="primary",
        icon=":material/play_arrow:",
        key="go-top",
    )
    decisions = {}
    for slug, review in reviews.items():
        messages = {}
        for issue in review.get("issues", []):
            if issue.get("audience") == "team":
                messages.setdefault(issue.get("ref"), []).append(issue["message"])
        with st.container(border=True):
            head, tick = st.columns([3, 2])
            head.markdown(f"### {batch.runs[slug].label}")
            include_city = tick.toggle("Include this city", value=True, key=f"city-{slug}")
            keep = []
            for p in review.get("parastatals", []):
                pid, check = p["id"], p.get("website_check")
                with st.container(border=True):
                    top, box = st.columns([5, 1])
                    who = (
                        "listed by your team"
                        if p["found_by"] == "Your team"
                        else "found by the agent"
                    )
                    flags = review_flags(p)
                    needs_review = "NEEDS REVIEW" in flags
                    top.markdown(
                        f"**{p['name']}** ({pid}), {who} " + " ".join(FLAG_BADGE[f] for f in flags)
                    )
                    if box.checkbox(
                        "Include",
                        value=p.get("include", True),
                        key=f"keep-{slug}-{pid}",
                        disabled=not include_city,
                    ):
                        keep.append(pid)
                    if p.get("why_included"):
                        if needs_review:
                            st.warning(p["why_included"], icon=":material/help:")
                        else:
                            st.caption(p["why_included"])
                    website = p.get("official_website") or "not confirmed"
                    if p.get("official_website") and p.get("website_status"):
                        website += f" ({p['website_status']})"
                    st.markdown(
                        f"Website: {website}  \n"
                        f"Law that created it: {p.get('governing_act') or 'not found'}  \n"
                        f"Current status: {p.get('current_status') or 'unknown'}  \n"
                        f"Questions to answer: "
                        f"{sum(not question_bank()[q].is_rollup for q in review['applicability'].get(pid, []))}"
                    )
                    if check:
                        with st.expander(
                            f"Website check: {check['score']}/100, {check['band']}",
                            icon=BAND_ICON.get(check["band"]),
                        ):
                            st.caption(check["url"])
                            for reason in check["reasons"]:
                                st.markdown(f"- {reason}")
                    for message in messages.get(pid, []):
                        st.warning(message, icon=":material/help:")
            websites = website_choices(slug, review.get("parastatals", []), include_city)
            decisions[slug] = (
                {"action": "edit", "parastatals": keep, "websites": websites}
                if include_city and keep
                else {"action": "stop"}
            )

    going = sum(d["action"] != "stop" for d in decisions.values())
    go, stop = st.columns([2, 3])
    bottom_go = go.button(
        f"Continue with {going} city(ies)",
        type="primary",
        disabled=not going,
        icon=":material/play_arrow:",
        key="go-bottom",
    )
    if (top_go or bottom_go) and going:
        batch.submit_review(decisions)
        st.rerun()
    if stop.button("Stop here (save the list, research nothing)", icon=":material/stop:"):
        batch.submit_review({slug: {"action": "stop"} for slug in reviews})
        st.rerun()


def sources_results(slug: str, run: PipelineRun):
    values = run.result or {}
    parastatals = values.get("parastatals", [])
    sources = values.get("final_sources", [])
    covered, missing = coverage_counts(values) if values.get("questions") else (0, 0)
    workbook = values.get("output_workbook")
    if workbook and "_Sources" in workbook:
        left, right = st.columns(2)
        if left.button(
            "Open the Sources workbook in Excel",
            type="primary",
            icon=":material/edit_document:",
            key=f"open-{slug}",
        ):
            open_file(Path(workbook))
            st.toast("Opening… Review it, save and close it, then run Step 2.")
        right.download_button(
            "Download the Sources workbook",
            Path(workbook).read_bytes(),
            Path(workbook).name,
            icon=":material/download:",
            key=f"dl-{slug}",
        )
        included = (
            ""
            if run.ulg
            else f"**{sum(p.include for p in parastatals)}** parastatal(s) included · "
        )
        st.markdown(
            f"{included}"
            f"**{sum(s.verification_status == 'Verified' for s in sources)}** citation(s) "
            f"verified · **{covered}** question(s) have a source · **{missing}** have none yet"
        )
        st.caption(team_rows_text(sources))
    if parastatals:
        st.table(
            pd.DataFrame(
                [
                    {
                        run.unit_label: f"{p.name} ({p.id})",
                        "Found by": p.found_by,
                        "Included": "Yes" if p.include else "No",
                        "Website": p.official_website or "not confirmed",
                        "Website check": f"{p.website_check.score}/100 ({p.website_check.band})"
                        if p.website_check
                        else "",
                    }
                    for p in parastatals
                ]
            ).set_index(run.unit_label)
        )


def answers_results(slug: str, run: PipelineRun):
    answers, issues = run.answers, run.issues
    questions = question_bank()
    if answers:
        st.write(headline(answers, issues))
    if run.output_dir and (workbook := next(run.output_dir.glob("ASICS_*.xlsx"), None)):
        if st.button(
            "Open the answers workbook in Excel",
            icon=":material/table_view:",
            key=f"open-wb-{slug}",
        ):
            open_file(workbook)
        st.download_button(
            f"Download the {run.label} answers workbook",
            workbook.read_bytes(),
            workbook.name,
            type="primary",
            icon=":material/download:",
            key=f"wb-{slug}",
        )
    if answers:
        st.table(
            pd.DataFrame(
                answer_summary(answers), columns=["Status", "Questions", "What it means"]
            ).set_index("Status")
        )
        rows = [
            {
                run.unit_label: a.parastatal_id,
                "Question": questions[a.question_id].raw_id,
                "Status": a.status,
                "Citation": a.citation_id,
                "Source": a.citation_url or None,
                "Where to find it": a.where_to_find,
                "Answer": a.answer or a.missing_evidence,
            }
            for a in sorted(answers, key=lambda a: (a.parastatal_id, questions[a.question_id].row))
        ]
        st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            column_config={
                "Question": st.column_config.TextColumn(width="small"),
                "Citation": st.column_config.TextColumn(width="small"),
                "Source": st.column_config.LinkColumn("Source", display_text="Open"),
            },
        )


def run_cost(usd: float | None) -> None:
    """The finished run's cost, with a link to every run's costs."""
    if usd is None:
        return
    row = st.container(horizontal=True, vertical_alignment="center")
    row.markdown(f":material/payments: This run cost **\\${usd:,.2f}** in Claude credit.")
    row.page_link(PAGES["costs"], label="All costs", icon=":material/arrow_forward:")


def results_panel(batch: BatchRun):
    runs = batch.runs
    done = sum(city_outcome(r) == "Done" for r in runs.values())
    problems = [(run.label, city_outcome(run)) for run in runs.values() if outcome_panel.is_problem(city_outcome(run))]
    saved = sum(outcome_panel.saved_count(run.workspace_dir()) for run in runs.values() if outcome_panel.is_problem(city_outcome(run)))
    outcome_panel.show_banner(done, len(runs), problems, saved=saved, spent=batch.cost)
    run_cost(batch.cost)
    for slug, run in runs.items():
        if outcome_panel.is_problem(city_outcome(run)):
            outcome_panel.build_button(run.workspace_dir(), f"{batch.label}-{slug}")
    if batch.label.startswith("Practice"):
        st.warning(PRACTICE_NOTE, icon=":material/school:")
    if batch.step == "answers" and done:
        st.info(
            "**Next:** review the answers, then run **Step 3: Score** for the cities that are "
            "done.",
            icon=":material/arrow_forward:",
        )
        st.page_link(PAGES["step3"], label="Go to Step 3", icon=":material/scoreboard:")
    if batch.step == "sources" and done:
        st.info(
            "**Next:** open each city's Sources workbook, check the parastatals and the "
            "Citation Sheet, add any sources you know, save and close it. Then run **Step 2: "
            "Answer questions**.",
            icon=":material/arrow_forward:",
        )
    for slug, run in runs.items():
        outcome = city_outcome(run)
        icon = next(
            (v for k, v in OUTCOME_ICON.items() if outcome.startswith(k)), ":material/error:"
        )
        with st.expander(f"{run.label}: {outcome}", icon=icon, expanded=len(runs) == 1):
            if batch.step == "sources":
                sources_results(slug, run)
            else:
                answers_results(slug, run)
            team = team_issues(run.issues)
            st.markdown(f"**Needs attention ({len(team)})**")
            for issue in team:
                show_issue(issue)
    if batch.summary_path and len(runs) > 1:
        st.download_button(
            "Download the index of all cities",
            batch.summary_path.read_bytes(),
            batch.summary_path.name,
            icon=":material/table_view:",
        )
    if st.button("Start another run", icon=":material/add:"):
        st.switch_page(PAGES["home"])


# ---------------------------------------------------------------------------------------
# City register
# ---------------------------------------------------------------------------------------
def register_page():
    header(
        "City register",
        "The cities to assess. The agent finds each city's parastatals itself.",
        "Settings",
    )
    path = settings.city_register
    st.write(
        "The list of cities lives in one Excel file that your team maintains. You only "
        "need each city's name, state and city government: the agent finds the "
        "parastatals itself. Edit it in Excel, save it, then press **Check again**."
    )
    st.caption(f"File: {path}")
    a, b, c = st.columns(3)
    if a.button(
        "Open in Excel", type="primary", icon=":material/edit_document:", disabled=not path.exists()
    ):
        open_file(path)
        st.toast("Opening the register… Save and close it when you're done.")
    b.button("Check again", icon=":material/refresh:")
    if path.exists():
        c.download_button(
            "Download a copy", path.read_bytes(), path.name, icon=":material/download:"
        )

    configs, issues = register()
    team = team_issues(issues)
    if team:
        st.subheader(f"Problems to fix ({len(team)})")
        st.caption(
            "To fix: press **Open in Excel**, change the row mentioned, save and close "
            "the file, then press **Check again**."
        )
        for issue in team:
            show_issue(issue)
    else:
        st.success("No problems found in the register.", icon=":material/check_circle:")

    from asics_agent.cities import TYPE_LABELS

    st.subheader(f"Cities ({len(configs)})")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "City": city.name,
                    "State": city.state,
                    "City government (ULG)": city.ulg or "⚠ missing",
                    "Parastatals listed by your team": len(city.parastatals),
                }
                for city in configs.values()
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    listed = [
        {
            "City": city.name,
            "ID": p.id,
            "Name": p.name,
            "Type": TYPE_LABELS[p.type],
            "Raises revenue": p.revenue_raising,
            "Capital works": p.capex_mandate,
            "Annual budget": p.has_annual_budget,
            "Chief executive": p.has_chief_executive,
        }
        for city in configs.values()
        for p in city.parastatals
    ]
    st.subheader(f"Parastatals listed by your team ({len(listed)})")
    st.caption(
        "Optional. The agent finds each city's parastatals itself; these are always "
        "included. The full list for each city is in its Sources workbook (City files)."
    )
    if listed:
        st.dataframe(pd.DataFrame(listed), hide_index=True, width="stretch")


def city_folders() -> list[Path]:
    """Real cities first, then practice ones."""
    roots = [settings.outputs_dir / "cities", settings.outputs_dir / "practice" / "cities"]
    return [p for root in roots if root.exists() for p in sorted(root.iterdir()) if p.is_dir()]


def city_workbooks() -> list[Path]:
    """Every Sources and answers workbook, newest first (practice ones included)."""
    root = settings.outputs_dir
    found = clean_run.find_workbooks(root, answers_patterns(settings))  # never a clean test run's files
    return sorted(
        (
            p
            for p in found
            if "re-checked" not in p.name
            and p.relative_to(root).parts[0] != OLD_OUTPUT_FOLDER  # an earlier layout
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def describe_recheck(path: Path) -> str:
    practice = " (practice)" if "practice" in path.parts else ""
    city = next((p.name for p in path.parents if p.parent.name == "cities"), "")
    kind = "Sources" if "_Sources" in path.name else "Answers"
    when = datetime.fromtimestamp(path.stat().st_mtime)
    return f"{city}{practice}: {kind}, re-checked {when:%d %b %Y %H:%M}"


def describe_workbook(path: Path) -> str:
    practice = " (practice)" if "practice" in path.parts else ""
    kind = "Sources" if path.stem.endswith("_Sources") else "Answers"
    city = path.parents[2].name if kind == "Answers" else path.parent.name
    when = datetime.fromtimestamp(path.stat().st_mtime)
    return f"{city}{practice}: {kind}, {when:%d %b %Y %H:%M}"


def files_page():
    import city_view_page

    city_view_page.render(
        city_folders(),
        open_file,
        zip_folder,
        header,
        answers_patterns(settings),
        settings.unit,
        settings,
    )


def recheck_page():
    header(
        "Re-check links",
        "Check that every link still opens and every quote is still on its page.",
        "Results",
    )
    st.write(
        "Before a review, check that every link in a city's workbook still opens and that each "
        "answer's quote is still on the page. The results are added as new columns in a copy "
        "of the workbook; your original is not changed."
    )
    workbooks = city_workbooks()
    source = st.radio(
        "Which workbook?", ["From past results", "Upload a workbook"], horizontal=True
    )
    path = None
    if source == "From past results" and workbooks:
        path = st.selectbox("City workbook", workbooks, format_func=describe_workbook)
    elif source == "Upload a workbook":
        upload = st.file_uploader("Workbook", type=["xlsx"])
        if upload:
            path = app_dir(settings) / "uploads" / upload.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(upload.getvalue())
            st.caption(
                "Tip: re-check from Past results where possible, so the saved copies stay linked."
            )
    if st.button("Re-check now", type="primary", disabled=path is None, icon=":material/link:"):
        with st.spinner("Opening every link… this can take a few minutes."):
            practice = "practice" in path.parts  # practice results stay offline
            client = (
                fake_http()
                if practice
                else make_http_client(settings.user_agent, settings.http_timeout)
            )
            out, summary = recheck_workbook(
                path, client, settings.user_agent, None if practice else settings
            )
        problems = summary.get("links with problems", 0) + summary.get(
            "quotes no longer on the page", 0
        )
        (st.warning if problems else st.success)(summary_text(summary))
        st.session_state["recheck-latest"] = str(out)
        st.download_button(
            "Download the re-checked workbook",
            out.read_bytes(),
            out.name,
            icon=":material/download:",
        )

    import city_view_page

    done = sorted(
        clean_run.find_rechecked(settings.outputs_dir),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if done:
        st.markdown("#### Results")
        latest = st.session_state.get("recheck-latest")
        index = next((i for i, p in enumerate(done) if str(p) == latest), 0)
        chosen = st.selectbox(
            "Re-check", done, index=index, format_func=lambda p: f"{describe_recheck(p)}"
        )
        city_view_page.recheck_view(chosen)


def costs_page():
    header(
        "Costs",
        "What each run cost in Claude credit, worked out from the tokens and web searches it "
        "used and the model's price. These are also what the next run's estimate is based on.",
        "Results",
    )
    records = costs.history(settings)
    if not records:
        st.info(
            "No paid runs yet. Each Step 1, 2 or 3 run (not practice runs) is listed here "
            "once it finishes.",
            icon=":material/receipt_long:",
        )
    else:
        month = datetime.now().strftime("%Y-%m")
        cols = st.columns(3)
        cols[0].metric("Spent in total", f"${sum(r.total for r in records):,.2f}")
        cols[1].metric(
            "This month",
            f"${sum(r.total for r in records if r.when.strftime('%Y-%m') == month):,.2f}",
        )
        cols[2].metric("Runs", len(records))
        steps = st.pills(
            "Step", [1, 2, 3], selection_mode="multi", format_func=lambda n: f"Step {n}"
        )
        shown = [r for r in records if not steps or r.step in steps]
        table = pd.DataFrame(
            [
                {
                    "When": r.when,
                    "Run": r.label,
                    "Step": f"Step {r.step}" if r.step else "–",
                    "Category": r.category_title or r.category or "–",
                    "Cities": ", ".join(r.cities) or "–",
                    "Work": costs.plural(r.work, r.unit) if r.work else "–",
                    "Cost": r.total,
                    "Per unit": r.per_unit,
                }
                for r in shown
            ]
        )
        st.dataframe(
            table,
            hide_index=True,
            width="stretch",
            column_config={
                "When": st.column_config.DatetimeColumn(format="D MMM YYYY, HH:mm"),
                "Cost": st.column_config.NumberColumn(format="$%.2f"),
                "Per unit": st.column_config.NumberColumn(
                    format="$%.3f", help="Cost per agency (Step 1), answer (2) or row (3)"
                ),
            },
        )
        with st.expander("Where the money went, by agent and model"):
            for r in shown[:20]:
                if not r.by_agent:
                    continue
                st.markdown(f"**{r.label}** · {r.when:%d %b %H:%M} · \\${r.total:,.2f}")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Agent · model": name,
                                "Calls": u.get("calls", 0),
                                "Input tokens": u.get("input", 0) + u.get("cache_write", 0),
                                "Cached": u.get("cache_read", 0),
                                "Output tokens": u.get("output", 0),
                                "Web searches": u.get("searches", 0),
                                "Cost": u.get("usd") or 0.0,
                            }
                            for name, u in r.by_agent.items()
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                    column_config={"Cost": st.column_config.NumberColumn(format="$%.2f")},
                )

    st.markdown("#### What the next run is estimated at")
    found, _ = load_categories(BASE_SETTINGS.agent_setup_dir)
    rows = []
    for name in category_names():
        v = found.get(name)
        if v is None:
            continue
        vs = category_settings(BASE_SETTINGS, name)
        for step in (1, 2, 3):
            usd, basis, _ = costs.rate(vs, step, vs.category)
            rows.append(
                {
                    "Category": v.title,
                    "Step": f"Step {step}",
                    "Cost per": costs.UNITS[step],
                    "US$": usd,
                    "Based on": basis,
                }
            )
        if (budget := float(getattr(vs, "scan_reading_budget_usd", 0) or 0)) > 0 and vs.staged_fetch:
            rows.append(
                {
                    "Category": v.title,
                    "Step": "Step 1, scan reading",
                    "Cost per": "run (at most)",
                    "US$": budget,
                    "Based on": "the scan_reading_budget_usd setting; spent only if scanned PDFs are found",
                }
            )
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        column_config={"US$": st.column_config.NumberColumn(format="$%.3f")},
    )
    st.caption(
        "Prices per million tokens (input / output): Claude Sonnet 5.5 \\$2 / \\$10; reading "
        "from the prompt cache costs a tenth of input, writing to it 1.25×. Web searches cost \\$10 "
        "per 1,000. Step 2 runs as batches at half price. Runs from before October 2026 have "
        "no step or work recorded."
    )


def setup_page():
    import agent_setup_page

    agent_setup_page.render(settings, register, open_file, show_issue, question_bank)


def step3_page():
    import scoring_page as page

    answer_mode_badge(settings)
    page.render_step3(settings, open_file, register, lambda: category_picker("step3"))


def scores_page():
    import scoring_page as page

    configs, _ = register()
    slug = st.session_state.get("city")
    answer_mode_badge(settings)
    page.render_scores(settings, open_file, configs[slug].name if slug in configs else None)


def reviews_page():
    import reviews_page as page

    answer_mode_badge(settings)
    page.render(settings, open_file)


def eval_page():
    import eval_page as page

    answer_mode_badge(settings)
    page.render(settings, open_file)


def help_page():
    header("Help", "How the tool works and how to review its results.")
    st.header("How it works: three steps")
    st.markdown(
        "1. **Step 1: Find parastatals and sources.** For each city, the agent finds the "
        "parastatals itself, checks each one's official website (with a score you can see "
        "point by point), then builds the **Citation Sheet**: the official sources needed to "
        "answer the questions. You review the parastatals before any sources are researched. "
        "(For the ULG category the agent profiles the city's ULG instead, so there are no "
        "parastatals to find or review, and each ULG question is answered once per city.)\n"
        "2. **You review the Sources workbook** (in **City files**). Untick parastatals or "
        "sources you don't want, and add any sources you know about. Nothing is answered yet.\n"
        "3. **Step 2: Answer questions.** Every answer uses **only** the Citation Sheet rows "
        "marked *Use for Answers? = Yes*, and names the **Citation ID** it relies on. If no "
        "source answers a question, it says so, and suggests what kind of source to add.\n"
        "4. **Step 3: Score.** Only after Step 2, and only while the Sources workbook hasn't "
        "changed since. Each question is scored from its Step 2 answer and the Citation Sheet; "
        "the AI never searches the web here. It must name the Citation ID and quote it word for "
        "word (checked in code); the document name and link are copied from the Citation "
        "Sheet. Where Step 2 found no evidence, the row is left for a person. Interns score "
        "the same workbook in Excel, with the same Step 2 evidence listed in their copy; the "
        "**Scores** page shows both side by side."
    )
    st.header("How the official website is checked")
    st.markdown(
        "Each candidate website gets points for: a government web address (gov.in / nic.in, "
        "+40); being linked from other government websites (+20, or +30 for two or more); "
        "opening properly (+10); saying it is run by the government or hosted by NIC (+10); a "
        "government email address (+10); Right to Information details (+5); a social media "
        "account also linked from a government page (+5); its name in the address or title "
        "(+5). Directories, Wikipedia and social media pages score 0.\n\n"
        "**70 or more: Official. 50 to 69: Probably official** (used, but please confirm). "
        "**Below 50: Not confirmed** (not used as the official website; sources are still "
        "researched). A gov.in / nic.in address with the parastatal's own name is treated as "
        "Probably official even if the automatic check couldn't open it, so you can confirm "
        "it by opening the link."
    )
    st.header("How to review the answers")
    st.markdown(
        "1. Open the answers workbook and start with the **Needs Attention** sheet.\n"
        "2. In the scoring sheet, **Citation ID** names the Citation Sheet row used. Click the "
        "**Citation URL**, then use **Where to Find It** and the **Search Phrase** (Ctrl+F on "
        "Windows, Cmd+F on Mac) to find the quote in **Evidence Excerpt**.\n"
        "3. If the website has changed, click **Open saved copy**.\n"
        "4. Choose **Agree / Disagree / Needs change** in **Reviewer Decision** and add a "
        "comment.\n"
        "5. Before sharing, use **Re-check links**."
    )
    st.header("What each status means")
    st.table(
        pd.DataFrame(
            [(s, m, a) for s, (m, a) in STATUS_HELP.items()],
            columns=["Status", "Meaning", "What to do"],
        ).set_index("Status")
    )
    st.header("How links are checked")
    st.markdown(
        "- **Only links found by a search, or added by your team, are used.** A link the AI "
        "wrote itself, or remembered, is thrown away.\n"
        "- **Each exact link is opened separately**, the way a browser would, without changing "
        "it. It must open and show real, readable content (not an error page, a login page, or "
        "just a summary of a document, as on some India Code pages).\n"
        "- **The page's content is saved**, so you can see exactly what was checked.\n"
        "- **Every quote is matched against the saved page.** If an answer's quote isn't on the "
        "page word for word, the answer is marked *Human Verification Required*."
    )
    st.table(
        pd.DataFrame(
            VERIFICATION_HELP.items(), columns=["Verification Status", "Meaning"]
        ).set_index("Verification Status")
    )


def home_page():
    configs, _ = register()
    city = configs.get(st.session_state.get("city"))
    header(
        f"{city.name} · {settings.category_title}"
        if city
        else f"Assess a city · {settings.category_title}",
        "Three steps, in order: find and review the sources (the Citation Sheet), answer the "
        "questions from those sources only, then score each answer from its citation. "
        + category_note(settings.unit),
    )
    current = run_store()["current"]
    if current and current.status in {"waiting_for_review", "waiting_for_sources"}:
        st.warning("**A run is waiting for your review.**", icon=":material/front_hand:")
        st.page_link(PAGES["run"], label="Review it now", icon=":material/arrow_forward:")
    elif current and current.status == "running":
        st.info(f"**A run is in progress:** {current.label}", icon=":material/hourglass_top:")
        st.page_link(PAGES["run"], label="See its progress", icon=":material/arrow_forward:")

    steps = [
        (
            1,
            "Find sources",
            STEP1_CARDS[settings.unit],
            "step1",
            "Start Step 1",
        ),
        (
            2,
            "Answer questions",
            "Answers each question using only the reviewed Citation Sheet, citing its row.",
            "step2",
            "Start Step 2",
        ),
        (
            3,
            "Score",
            "After Step 2: scores each answer from its citation. The AI and interns fill in "
            "the same scoring workbook.",
            "step3",
            "Start Step 3",
        ),
    ]
    for column, (number, title, text, page, label) in zip(st.columns(3), steps, strict=True):
        with column.container(border=True):
            step_card(number, title, text)
            st.page_link(PAGES[page], label=label, icon=":material/arrow_forward:")

    st.page_link(
        PAGES["plan"],
        label="Run several categories and steps for your cities in one go",
        icon=":material/playlist_play:",
    )
    index = (BASE_SETTINGS.outputs_root or BASE_SETTINGS.outputs_dir) / "START_HERE.xlsx"
    if index.exists():
        row = st.container(horizontal=True, vertical_alignment="center")
        row.caption(
            "**Looking for a file?** START_HERE.xlsx in the outputs folder lists every city's "
            "latest workbooks, for every category."
        )
        if row.button("Open START_HERE.xlsx", icon=":material/table_view:"):
            refresh_index(BASE_SETTINGS)
            open_file(index)
    st.markdown("#### Your cities")
    cities_overview()
    st.caption(
        "Want to try it first? Tick *Practice with sample data* on Step 1: it's free "
        "and takes seconds."
    )


STAGES = {  # stage -> (label shown in the table, what to do next)
    "not_started": ("⚪ Not started", "Find sources (Step 1)"),
    "sources": ("🔵 Sources ready", "Review sources, then answer (Step 2)"),
    "changed": ("🟠 Sources changed", "Answer again (Step 2)"),
    "answered": ("🟢 Answered", "Score (Step 3)"),
    "scored": ("🟣 Scored", "Review the scores"),
}


@st.cache_data(show_spinner=False)
def _city_status(
    sources: str | None, sources_mtime: float, evidence: str, last_answers: float | None
) -> dict:
    """A city's stage and counts. Cached until its Sources workbook or answers change."""
    if sources is None:
        return {"stage": "not_started", "parastatals": None, "ready": None}
    parastatals, citations, _ = read_sources_workbook(Path(sources), Path(evidence))
    stage = (
        "sources"
        if last_answers is None
        else "answered"
        if last_answers >= sources_mtime
        else "changed"
    )
    return {
        "stage": stage,
        "parastatals": sum(p.include for p in parastatals),
        "ready": sum(c.use_for_answers and c.verification_status == "Verified" for c in citations),
    }


def city_status(city, vs) -> dict:
    """Where one city is up to in one category (`vs`: the category's settings)."""
    workspace = workspace_for(vs.outputs_dir, city.name)
    sources = sources_path(workspace, city.name)
    answers = sorted(answers_files(workspace, vs), key=lambda p: p.stat().st_mtime)
    exists = sources.exists()
    status = _city_status(
        str(sources) if exists else None,
        sources.stat().st_mtime if exists else 0.0,
        str(workspace / "evidence"),
        answers[-1].stat().st_mtime if answers else None,
    )
    times = ([sources.stat().st_mtime] if exists else []) + (
        [answers[-1].stat().st_mtime] if answers else []
    )
    if status["stage"] == "answered" and answers:
        import scoring_page

        scored = scoring_page.city_scored_at(vs, city.name)
        if scored and datetime.fromisoformat(scored).timestamp() >= answers[-1].stat().st_mtime:
            status = {**status, "stage": "scored"}
    return {
        **status,
        "sources_path": sources if exists else None,
        "answers_path": answers[-1] if answers else None,
        "last": datetime.fromtimestamp(max(times)) if times else None,
    }


def cities_overview() -> None:
    """All cities in one compact, filterable table; actions for the selected city below."""
    configs, _ = register()
    if not configs:
        st.caption("No cities yet. Add one in the City register.")
        return
    names = category_names()
    per_category = {n: category_settings(BASE_SETTINGS, n) for n in names}
    all_status = {
        slug: {n: city_status(city, vs) for n, vs in per_category.items()}
        for slug, city in configs.items()
    }
    statuses = {slug: by_category[settings.category] for slug, by_category in all_status.items()}
    counts = {stage: sum(s["stage"] == stage for s in statuses.values()) for stage in STAGES}

    left, right = st.columns([3, 1], vertical_alignment="bottom")
    options = ["all", *[stage for stage in STAGES if counts[stage]]]
    stage = (
        left.pills(
            "Show",
            options,
            default="all",
            key="home-stage",
            format_func=lambda o: (
                f"All {len(configs)}" if o == "all" else f"{STAGES[o][0]} {counts[o]}"
            ),
        )
        or "all"
    )
    search = right.text_input(
        "Search", placeholder="City or state", key="home-search", label_visibility="collapsed"
    )

    rows = []
    for slug, city in configs.items():
        status = statuses[slug]
        if stage != "all" and status["stage"] != stage:
            continue
        if search and search.lower() not in f"{city.name} {city.state}".lower():
            continue
        row = {"slug": slug, "City": city.name, "State": city.state}
        for n in names:  # each category's progress
            row[CATEGORY_TITLES.get(n, n.title())] = STAGES[all_status[slug][n]["stage"]][0]
        # Text throughout, so each column has one type (numbers mixed with "–" break Arrow)
        parastatals = next(
            (
                all_status[slug][n]["parastatals"]
                for n, vs in per_category.items()
                if vs.unit == "parastatal"
            ),
            None,
        )
        row |= {
            "Parastatals": "–" if parastatals is None else str(parastatals),
            f"Citations ready ({settings.category_title})": "–"
            if status["ready"] is None
            else str(status["ready"]),
            "Last activity": status["last"].strftime("%d %b %Y") if status["last"] else "",
            f"Next step ({settings.category_title})": STAGES[status["stage"]][1],
        }
        rows.append(row)
    if not rows:
        st.caption("No cities match.")
        return
    frame = pd.DataFrame(rows)
    event = st.dataframe(
        frame.drop(columns=["slug"]),
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        key="home-cities",
        height=min(35 * len(rows) + 45, 420),
    )
    picked = event.selection.rows if event else []
    if not picked:
        st.caption(
            f"Select a city to see what you can do next in {settings.category_title} "
            "(the category chosen in the sidebar)."
        )
        return
    slug = frame.iloc[picked[0]]["slug"]
    city_actions(slug, configs[slug], statuses[slug])


def city_actions(slug: str, city, status: dict) -> None:
    """The action bar for the selected city."""
    with st.container(border=True):
        st.markdown(
            f"**{city.name}** · {STAGES[status['stage']][0]} · Next: {STAGES[status['stage']][1]}"
        )
        bar = st.container(horizontal=True)
        if status["stage"] == "not_started":
            if bar.button("Find sources", type="primary", icon=":material/travel_explore:"):
                go_to_step("step1", slug)
            return
        if status["stage"] == "answered":
            if bar.button(
                "Score",
                type="primary",
                icon=":material/scoreboard:",
                help="Go to Step 3 for this city",
            ):
                go_to_step("step3", slug)
        if status["stage"] == "scored":
            if bar.button("See scores", type="primary", icon=":material/leaderboard:"):
                st.switch_page(PAGES["scores"])
            if bar.button("Score again", icon=":material/scoreboard:"):
                go_to_step("step3", slug)
        if status["stage"] in {"answered", "scored"}:
            if bar.button(
                "Open answers",
                icon=":material/table_view:",
                help="Opens the latest answers workbook in Excel",
            ):
                open_file(status["answers_path"])
        if bar.button(
            "View",
            type="primary" if status["stage"] not in {"answered", "scored"} else "secondary",
            icon=":material/visibility:",
            help="See its parastatals, citations and answers here",
        ):
            view_city(city)
        if bar.button("Sources in Excel", icon=":material/edit_document:"):
            open_file(status["sources_path"])
        label = "Answer again" if status["stage"] in {"answered", "scored", "changed"} else "Answer"
        if bar.button(label, icon=":material/task_alt:", help="Go to Step 2 for this city"):
            go_to_step("step2", slug)
        if bar.button(
            "Find more sources",
            icon=":material/travel_explore:",
            help="Run Step 1 again for this city",
        ):
            go_to_step("step1", slug)


def view_city(city) -> None:
    """Open the city view (City files) on this city."""
    st.session_state["view-city"] = workspace_for(settings.outputs_dir, city.name).name
    st.session_state["city-next"] = city.slug
    st.switch_page(PAGES["files"])


def go_to_step(page: str, slug: str) -> None:
    """Open Step 1, 2 or 3 with this city already selected."""
    st.session_state["city-next"] = slug
    if page == "step3":  # Step 3 lists cities by name
        configs, _ = register()
        st.session_state["preselect-step3"] = [configs[slug].name]
    else:
        st.session_state[f"preselect-{page}"] = [slug]
    st.switch_page(PAGES[page])


def run_title() -> str:
    current = run_store()["current"]
    if current and current.status in {"waiting_for_review", "waiting_for_sources"}:
        return "Current run · needs you"
    if current and current.status == "running":
        return "Current run · working"
    return "Current run"


PAGES = {
    "home": st.Page(home_page, title="Home", icon=":material/home:", default=True),
    "plan": st.Page(plan_page, title="Run steps", icon=":material/playlist_play:"),
    "step1": st.Page(step1_page, title="Step 1 · Find sources", icon=":material/travel_explore:"),
    "step2": st.Page(step2_page, title="Step 2 · Answer questions", icon=":material/task_alt:"),
    "step3": st.Page(step3_page, title="Step 3 · Score", icon=":material/scoreboard:"),
    "run": st.Page(run_page, title=run_title(), icon=":material/pending:", url_path="run_page"),
    "files": st.Page(files_page, title="City files", icon=":material/folder_open:"),
    "recheck": st.Page(recheck_page, title="Re-check links", icon=":material/link:"),
    "register": st.Page(register_page, title="City register", icon=":material/location_city:"),
    "setup": st.Page(setup_page, title="Agent setup", icon=":material/psychology:"),
    "checks": st.Page(checks_page, title="Question bank check", icon=":material/rule:"),
    "scores": st.Page(scores_page, title="Scores", icon=":material/leaderboard:"),
    "reviews": st.Page(reviews_page, title="Reviews", icon=":material/rate_review:"),
    "eval": st.Page(eval_page, title="Eval", icon=":material/analytics:"),
    "costs": st.Page(costs_page, title="Costs", icon=":material/payments:"),
    "help": st.Page(help_page, title="Help", icon=":material/help:"),
}
navigation = st.navigation(
    {
        "": [PAGES["home"]],
        "Assess": [PAGES["plan"], PAGES["step1"], PAGES["step2"], PAGES["step3"], PAGES["run"]],
        "Results": [
            PAGES["files"],
            PAGES["scores"],
            PAGES["reviews"],
            PAGES["eval"],
            PAGES["costs"],
            PAGES["recheck"],
        ],
        "Settings": [PAGES["register"], PAGES["setup"], PAGES["checks"]],
        "Support": [PAGES["help"]],
    },
    expanded=True,  # show every page; don't fold the last ones behind "View more"
)
sidebar_footer()
navigation.run()
