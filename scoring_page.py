"""The app's Step 3 · Score page and the Scores page (view only).

Step 3 comes after Step 2: a city can be scored once Step 2 has answered it with the current
Citation Sheet. The AI scores from Step 2's answers and citations only; people score in Excel
(their copies list the same Step 2 evidence). The Scores page shows both side by side."""

import dataclasses
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from asics_agent.hosting import can_open
from asics_agent.legacy_names import current_label
from asics_agent.scoring import human, workflow
from asics_agent.scoring.ai import scored_cities
from asics_agent.scoring.phase2 import phase2_status
from asics_agent.scoring.recalc import soffice

OPEN = {"file": None}  # the app's "open in Excel" function, set by the page


def _file_card(report, path: Path, open_file, key: str) -> None:
    with st.container(border=True):
        text, buttons = st.columns([3, 2], vertical_alignment="center")
        text.markdown(f"**{path.name}**  \n{report.about.get(path, '')}")
        if not path.exists():
            buttons.caption("Not there any more.")
            return
        row = buttons.container(horizontal=True)
        if (
            can_open(open_file)
            and path.suffix == ".xlsx"
            and row.button(
                "Open",
                key=f"{key}-open",
                icon=":material/table_view:",
                help="Opens it in Excel on this computer",
            )
        ):
            open_file(path)
        row.download_button(
            "Download",
            path.read_bytes(),
            file_name=path.name,
            key=f"{key}-dl",
            icon=":material/download:",
        )
        if path.name.endswith("_ai.xlsx"):
            _scores_preview(path, key)


def _scores_preview(path: Path, key: str) -> None:
    summary = _ai_summary(str(path), path.stat().st_mtime)
    with st.expander("See the scores here", expanded=False):
        if summary.empty:
            st.caption("Nothing scored yet.")
            return
        st.caption(
            "The same as the workbook's first sheet. **Step 2 answer** is what Step 2 found in "
            "the Citation Sheet; the AI checked it against the source and the workbook turned "
            "its inputs into the **AI score**. 0 means the source shows the provision or "
            "practice is absent; blank means it's left for a person (see Status). Enter your "
            "own scores in the yellow columns in Excel."
        )
        show = st.segmented_control(
            "Show",
            ["All", "Scored by AI", "Left for a person"],
            default="All",
            key=f"{key}-show",
        )
        view = summary if show in (None, "All") else summary[summary["Status"] == show]
        st.dataframe(
            view,
            hide_index=True,
            width="stretch",
            height=380,
            column_config={"Link": st.column_config.LinkColumn("Link", display_text="Open")},
        )


def show_report(report: workflow.StepReport, open_file=None, key: str = "report") -> None:
    """What happened, why rows need a person, the files (open or download), what next."""
    open_file = open_file or OPEN["file"]
    for line in report.done:
        st.success(line, icon=":material/check_circle:")
    if report.cost is not None:
        st.markdown(
            f":material/payments: The AI scoring cost **\\${report.cost:,.2f}** in Claude credit."
        )
    if report.breakdown:
        st.markdown("**Why rows were left for a person**")
        st.dataframe(
            pd.DataFrame(report.breakdown, columns=["Reason", "Rows"]),
            hide_index=True,
            width="stretch",
        )
    if report.files:
        main = [f for f in report.files if f not in report.other]
        for i, path in enumerate(main):
            _file_card(report, path, open_file, f"{key}-{i}")
        rest = [f for f in report.files if f in report.other]
        if rest:
            with st.expander(f"Other files ({len(rest)})"):
                for i, path in enumerate(rest):
                    _file_card(report, path, open_file, f"{key}-o{i}")
    if report.unregistered:
        st.warning(
            f"**Merged, but not in the register ({len(report.unregistered)}).** The AI cannot "
            "score these yet: " + "; ".join(report.unregistered) + ".",
            icon=":material/warning:",
        )
    if report.skipped:
        with st.container(border=True):
            st.markdown(f"**Skipped by your choice ({len(report.skipped)})**")
            for line in report.skipped:
                st.markdown(f"- {line}")
    if report.next_steps:
        st.markdown("**What next**")
        st.markdown("\n".join(f"{n}. {step}" for n, step in enumerate(report.next_steps, 1)))
    if report.problems:
        with st.container(border=True):
            st.markdown(f"**Needs a look ({len(report.problems)})**")
            for line in report.problems:
                st.markdown(f"- {line}")


@st.cache_data(show_spinner=False)
def _ai_summary(path: str, mtime: float) -> pd.DataFrame:
    """The review sheet of the AI's workbook (calculated scores included)."""
    from asics_agent.scoring.ai import OLD_REVIEW_SHEETS, REVIEW_SHEET

    sheets = pd.ExcelFile(path).sheet_names
    name = next((n for n in (REVIEW_SHEET, *OLD_REVIEW_SHEETS) if n in sheets), None)
    if name is None:  # an AI workbook from before this sheet existed
        return pd.DataFrame()
    frame = pd.read_excel(path, sheet_name=name, keep_default_na=False, na_values=[""])
    frame = frame.fillna("")
    columns = [
        "Question",
        "Row",
        "Question text",
        "AI score",
        "Max score",
        "★ Your score",
        "Agrees with AI?",
        "Final score",
        "Score used",
        "Status",
        "Step 2 status",
        "Step 2 answer",
        "Citation",
        "Link",
        "AI's reasoning",
        "Why left for a person",
    ]
    return _shown(frame[[c for c in columns if c in frame.columns]])


CODE_TITLES: dict[str, str] = {}  # scoring code -> category title ("UPD" -> "ULG"); see _titles


def _titles(settings) -> None:
    """The files and sheets are named by scoring code (UPD is the ULG's); the page says ULG."""
    from asics_agent.categories import load_categories

    found, _ = load_categories(settings.agent_setup_dir)
    CODE_TITLES.clear()
    CODE_TITLES.update({c.scoring_code: c.title for c in found.values()})


def _title(code: str) -> str:
    return CODE_TITLES.get(code, code)


def _shown(frame: pd.DataFrame) -> pd.DataFrame:
    """Score columns mix numbers with "?" / "NA": show them as text. Scoring codes (UPD) are
    shown as the category's title (ULG)."""
    mixed = [c for c in frame.columns if frame[c].dtype == object]
    frame = frame.astype({c: str for c in mixed}).replace({"nan": "", "None": ""})
    if "Category" in frame:
        frame = frame.assign(Category=frame["Category"].map(_title))
    return frame.rename(
        columns=lambda c: next(
            (
                f"{t}{c[len(code) :]}"
                for code, t in CODE_TITLES.items()
                if c.startswith(f"{code} (")
            ),
            c,
        )
    )


@st.cache_data(show_spinner=False)
def _sheet(path: str, sheet: str, mtime: float) -> pd.DataFrame:
    return pd.read_excel(path, sheet_name=sheet, keep_default_na=False, na_values=[""])


# -- the AI run, in the background (survives leaving the page) ----------------------------


@st.cache_resource
def _jobs() -> dict:
    return {"current": None}


def _start_ai(settings, scoring_code, codes, cities, practice) -> None:
    job = {
        "started": datetime.now(),
        "done": 0,
        "total": 0,
        "report": None,
        "error": None,
        "cities": cities,
        "practice": practice,
    }

    def progress(i, n):
        job["done"], job["total"] = i, n

    def work():
        try:
            job["report"] = workflow.ai_score(
                settings,
                scoring_code,
                codes=codes,
                cities=cities,
                practice=practice,
                on_progress=progress,
            )
        except Exception as exc:  # shown on the page; details in the terminal
            job["error"] = f"{type(exc).__name__}: {exc}"

    _jobs()["current"] = job
    threading.Thread(target=work, daemon=True, name="step3-ai").start()


def ai_running() -> bool:
    job = _jobs()["current"]
    return bool(job and job["report"] is None and job["error"] is None)


@st.fragment(run_every=2)
def _ai_progress() -> None:
    job = _jobs()["current"]
    if job is None:
        return
    who = ", ".join(job["cities"]) + (" (practice)" if job["practice"] else "")
    if (job["report"] or job["error"]) and not job.get("shown"):
        job["shown"] = True  # finished: refresh the whole page once (buttons, city table)
        st.rerun(scope="app")
    if job["report"] is None and job["error"] is None:
        total = job["total"]
        text = (
            f"Scoring {who}: {job['done']} of {total} rows"
            if total
            else f"Scoring {who}: preparing…"
        )
        st.progress(job["done"] / total if total else 0.0, text=text)
        st.caption("You can leave this page; scoring carries on.")


def _ai_result() -> None:
    """The last finished AI scoring: outside the live part, so its buttons stay put."""
    job = _jobs()["current"]
    if job is None or (job["report"] is None and job["error"] is None):
        return
    who = ", ".join(job["cities"]) + (" (practice)" if job["practice"] else "")
    st.markdown(f"#### Last AI scoring · {who} · {job['started']:%d %b %H:%M}")
    if job["error"]:
        st.error(f"Step 3 stopped: {job['error']}", icon=":material/error:")
    else:
        show_report(job["report"], key="ai")


# -- Step 3 · Score ------------------------------------------------------------------------


def _readiness(settings, register, practice: bool) -> pd.DataFrame:
    outputs = settings.outputs_dir / "practice" if practice else settings.outputs_dir
    scoring = settings.scoring_dir / "practice" if practice else settings.scoring_dir
    scored = scored_cities(scoring, workflow.step3_category(settings))
    rows = []
    for city in register.values():
        status = phase2_status(dataclasses.replace(settings, outputs_dir=outputs), city.name)
        last = scored.get(city.name, "")
        stale = bool(last and status.answered_at and status.answered_at.isoformat() > last)
        rows.append(
            {
                "City": city.name,
                "Ready for Step 3?": "✅ Ready" if status.ready else "⏳ Not yet",
                "Step 2": status.reason,
                "AI scored": (
                    datetime.fromisoformat(last).strftime("%d %b %Y %H:%M")
                    + (" (before the latest answers)" if stale else "")
                )
                if last
                else "–",
            }
        )
    return pd.DataFrame(rows)


@st.cache_data(show_spinner=False)
def _template_codes(paths: tuple, mtimes: tuple) -> list[str]:
    """The question codes of the category's templates (their question sheets)."""
    from openpyxl import load_workbook

    from asics_agent.scoring.template_import import read_structures

    codes = []
    for path in paths:
        try:
            codes += list(read_structures(load_workbook(path)))
        except Exception:
            continue
    return codes


def _ai_section(settings, register_fn, category_picker=None) -> None:
    scoring_code = workflow.step3_category(settings)
    st.markdown(f"#### AI scoring · {settings.category_title}")
    st.caption(
        "The AI scores each question from its Step 2 answer and the reviewed Citation Sheet, "
        "with no web research. It must name the Citation ID and quote it word for word; both "
        "are checked. Where Step 2 found no evidence, the row is left for a person."
    )
    st.caption(
        "Each ULG question is answered once per city."
        if settings.unit == "ulg"
        else "Each applicable question is answered separately for every parastatal in this "
        "city. The parastatals can differ between cities."
    )
    practice = st.toggle(
        "Practice with sample data (free; uses the practice cities from Steps 1 and 2)",
        key="step3-practice",
    )
    if practice:
        from asics_agent.cities import load_register

        register, _ = (
            load_register(settings.outputs_dir / "practice" / "practice_register.xlsx")
            if (settings.outputs_dir / "practice" / "practice_register.xlsx").exists()
            else ({}, [])
        )
    else:
        register, _ = register_fn()
    if not register:
        st.info(
            "No cities yet."
            + (
                " Run a practice Step 1 and Step 2 first."
                if practice
                else " Add them in the City register."
            )
        )
        return
    table = _readiness(settings, register, practice)
    st.dataframe(table, hide_index=True, width="stretch")
    ready = table.loc[table["Ready for Step 3?"].str.startswith("✅"), "City"].tolist()
    if not ready:
        st.warning(
            "No city is ready yet. Step 3 comes after Step 2: answer a city's questions first.",
            icon=":material/hourglass_top:",
        )
        return
    preselect = [c for c in st.session_state.pop("preselect-step3", []) if c in ready]
    if preselect:
        st.session_state["step3-cities"] = preselect
    cities = st.multiselect(
        "Cities to score", ready, key="step3-cities", placeholder="Choose cities that are ready"
    )
    if category_picker:
        category_picker()  # the category comes after the cities
    template = None
    if settings.scoring_templates:  # the team's templates: the questions are their sheets
        question_codes = _template_codes(
            tuple(str(p) for p in settings.scoring_templates),
            tuple(p.stat().st_mtime for p in settings.scoring_templates if p.exists()),
        )
    elif not practice:
        _, templates, _ = workflow._plan(settings)
        template = templates.get(scoring_code)
        if template is None:
            st.error(
                f"There's no {scoring_code} scoring workbook on the Categories sheet of the "
                "assignments workbook (see People's scoring below)."
            )
            return
        question_codes = list(template.questions)
    else:
        question_codes = []
    codes = st.multiselect(
        "Questions (leave empty for all)",
        question_codes,
        key="step3-codes",
        disabled=practice and not settings.scoring_templates,
        placeholder="All questions",
    )
    if soffice() is None:
        st.warning(
            "LibreOffice isn't installed, so the AI's scores can't be calculated yet. "
            "Install it (free) from libreoffice.org.",
            icon=":material/warning:",
        )
    if ai_running():
        st.button("Scoring is running…", disabled=True, icon=":material/hourglass_top:")
    elif st.button(
        "Start Step 3 (AI scoring)",
        type="primary",
        icon=":material/play_arrow:",
        disabled=not cities,
    ):

        def start():
            _start_ai(settings, scoring_code, codes or None, cities, practice)
            st.rerun()

        if practice:
            start()
        else:
            from asics_agent import costs
            from asics_agent.categories import load_bank
            from ui import confirm_cost

            questions, _ = load_bank(settings)
            by_name = {c.name: c for c in register.values()}
            rows = sum(
                costs.planned_answers(settings, by_name[c], questions, codes or None)
                for c in cities
                if c in by_name
            )
            confirm_cost(costs.estimate(settings, 3, rows), start, "Step 3")
    _ai_progress()
    _ai_result()


def _people_section(settings, open_file) -> None:
    if settings.scoring_templates:  # the team's templates: upload, check, store, merge
        import people_page

        people_page.render(settings, open_file)
        return
    st.markdown("#### People's scoring")
    st.caption(
        "Interns score in Excel; their scores are the golden dataset for checking the AI. For "
        f"{settings.category_title}, each copy includes only cities Step 2 "
        "has answered, and a **Step 2 evidence** sheet with the citation for every row."
    )
    st.markdown(
        "1. **Assign questions** in the assignments workbook: who scores which questions for "
        "which cities. One question can be split between interns by city.\n"
        "2. **Make interns' copies.** Existing copies are never replaced.\n"
        "3. Interns fill in their copies in Excel.\n"
        "4. **Merge and calculate** puts everyone's work together and updates the scores. Run "
        "it as often as you like."
    )
    row = st.container(horizontal=True)
    assignments = workflow.assignments_path(settings)
    if can_open(open_file) and row.button(
        "Open the assignments workbook", icon=":material/assignment_ind:"
    ):
        open_file(assignments)
    row.download_button(
        "Download the assignments workbook",
        assignments.read_bytes(),
        file_name=assignments.name,
        key="dl-assignments",
        icon=":material/download:",
    )
    if row.button("Check workbooks", icon=":material/rule:"):
        with st.spinner("Checking…"):
            st.session_state["scoring-report"] = workflow.check(settings)
    if row.button("Make interns' copies", icon=":material/content_copy:"):
        with st.spinner("Making copies…"):
            st.session_state["scoring-report"] = workflow.prepare(settings)
    if row.button("Merge and calculate", icon=":material/calculate:"):
        with st.spinner("Merging and calculating (about a minute per category)…"):
            st.session_state["scoring-report"] = workflow.merge(settings)
    if report := st.session_state.get("scoring-report"):
        st.markdown(f"##### {report.title}")
        show_report(report, key="people")
    _interns(settings, open_file)


def _interns(settings, open_file) -> None:
    plan, _, _ = workflow._plan(settings)
    if not plan.assignments:
        return
    rows = []
    for a in plan.assignments:
        path = human.intern_file(settings.scoring_dir, a.category, a.intern)
        rows.append(
            {
                "Category": a.category,
                "Intern": a.intern,
                "Questions": ", ".join(a.questions),
                "Rows": len(a.rows),
                "Copy made?": "Yes" if path.exists() else "Not yet",
            }
        )
    with st.expander(f"Interns ({len(rows)} assignments)", icon=":material/group:"):
        picked = st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            key="scoring-interns",
        )
        if picked.selection.rows:
            a = plan.assignments[picked.selection.rows[0]]
            path = human.intern_file(settings.scoring_dir, a.category, a.intern)
            if path.exists():
                row = st.container(horizontal=True)
                row.download_button(
                    f"Download {path.name}",
                    path.read_bytes(),
                    file_name=path.name,
                    key=f"dl-copy-{path.name}",
                    icon=":material/download:",
                )
                if can_open(open_file) and row.button(
                    f"Open {path.name}", icon=":material/table_view:"
                ):
                    open_file(path)
        for path in sorted((settings.scoring_dir / "merged").glob("*_human.xlsx")):
            st.markdown(f"**Latest merge · {path.stem.replace('_human', '')}**")
            st.dataframe(
                _sheet(str(path), "Merge report", path.stat().st_mtime),
                hide_index=True,
                width="stretch",
            )
            row = st.container(horizontal=True)
            row.download_button(
                "Download merged workbook",
                path.read_bytes(),
                file_name=path.name,
                key=f"dl-merged-{path.name}",
                icon=":material/download:",
            )
            if can_open(open_file) and row.button(
                "Open merged workbook", key=f"open-{path}", icon=":material/table_view:"
            ):
                open_file(path)


def _mode_section(settings) -> None:
    """The mode of each AI scoring file, and of the Step 2 answers of the cities it scored. A warning shows when
    Step 2, Step 3 and the setting now are not in the same mode."""
    from asics_agent import run_info
    from asics_agent.scoring import compare_run
    from asics_agent.scoring.template_fill import read_info
    from ui import mode_panel

    if not settings.scoring_templates:
        return
    infos = [read_info(p) for p in compare_run.ai_files(settings, compare_run.DRAFT)]
    if not infos:
        return
    step3 = run_info.combine_modes([run_info.step3_mode(i) for i in infos])
    cities = {c for i in infos for c in (i.get("cities") or {})}
    step2 = run_info.combine_modes(
        [run_info.step2_mode(phase2_status(settings, c).answers) for c in sorted(cities)]
        if cities
        else []
    )
    mode_panel(settings, step2, step3)


def render_step3(settings, open_file, register_fn, category_picker=None) -> None:
    from ui import header

    _titles(settings)

    OPEN["file"] = open_file

    header(
        "Score",
        "After Step 2: score each question from its answer and citation. The AI "
        "and people fill in the same scoring workbook; compare them on the Scores page.",
        "Step 3",
    )
    tabs = st.tabs(["AI scoring", "People's scoring"])
    with tabs[0]:
        _mode_section(settings)
        _ai_section(settings, register_fn, category_picker)
    with tabs[1]:
        _people_section(settings, open_file)


# -- Scores (view only) --------------------------------------------------------------------


def render_scores(settings, open_file, city: str | None = None) -> None:
    from ui import header

    _titles(settings)
    if settings.scoring_templates:  # scored in the team's templates: consolidated and compare
        import compare_page

        compare_page.render(settings, open_file, city)
        return

    header(
        "Scores",
        "City scores from people and from the AI, side by side. Edit scores in "
        "Excel; this page only shows them.",
        "Results",
    )
    row = st.container(horizontal=True, vertical_alignment="center")
    row.caption(
        "Entered your own scores (★ Your score) in Excel? Save and close the workbook, then "
        "update: the totals use your score wherever you entered one."
    )
    if row.button("Update scores", icon=":material/refresh:", type="primary"):
        with st.spinner("Recalculating the scoring workbooks…"):
            report = workflow.refresh_scores(settings)
        for line in report.done:
            st.toast(line)
        for line in report.problems:
            st.warning(line, icon=":material/warning:")
        st.cache_data.clear()
    path = settings.scoring_dir / "results" / workflow.RESULTS_FILE
    practice = settings.scoring_dir / "practice" / "results" / workflow.RESULTS_FILE
    if practice.exists() and st.toggle(
        "Show practice results (sample AI scores)", key="scores-practice"
    ):
        path = practice
    if not path.exists():
        st.info("No scores yet. Run Step 3 (after Step 2) to see them here.")
        return
    cities = _sheet(str(path), "City scores", path.stat().st_mtime)
    cities = cities[cities["City"].notna() & ~cities["City"].astype(str).str.startswith("ASICS")]
    scored = [
        c for c in cities.columns if "(" in c and not c.startswith(("ASICS", "Main questions"))
    ]
    for source in ("People", "AI"):
        cols = [c for c in scored if c.endswith(f"({source})")]
        if cols:
            numbers = cities[cols].apply(pd.to_numeric, errors="coerce")
            cities[f"ASICS score ({source})"] = numbers.mean(axis=1).round(2)
    st.markdown(
        "**City scores**: each category out of 10; the ASICS score is their average. "
        "Scores are provisional while main questions are not yet scored."
    )
    st.dataframe(_shown(cities), hide_index=True, width="stretch")

    questions = _sheet(str(path), "Question scores", path.stat().st_mtime).rename(
        columns=current_label  # an older results file has the old header
    )
    st.markdown("**Question scores**")
    left, mid, right = st.columns(3)
    category = left.selectbox(
        "Category",
        ["All", *questions["Category"].dropna().unique()],
        format_func=_title,
    )
    city = mid.selectbox("City", ["All", *questions["City"].dropna().unique()])
    only = right.toggle("Only where people and AI differ", value=False)
    view = questions
    if category != "All":
        view = view[view["Category"] == category]
    if city != "All":
        view = view[view["City"] == city]
    if only:
        view = view[view["Same score?"] == "No"]
    st.dataframe(_shown(view), hide_index=True, width="stretch", height=420)
    row = st.container(horizontal=True)
    if can_open(open_file) and row.button(
        "Open the results workbook", icon=":material/table_view:"
    ):
        open_file(path)
    row.download_button(
        "Download it", path.read_bytes(), file_name=path.name, icon=":material/download:"
    )
    ai = settings.scoring_dir / ("practice/ai" if path == practice else "ai")
    for copy in sorted(ai.glob("*_ai.xlsx")):
        label = _title(copy.stem.replace("_ai", ""))
        row.download_button(
            f"Download the AI's workbook ({label})",
            copy.read_bytes(),
            file_name=copy.name,
            key=f"dl-ai-{copy}",
            icon=":material/download:",
        )
        if can_open(open_file) and row.button(
            f"Open the AI's workbook ({label})",
            icon=":material/smart_toy:",
            key=f"open-{copy}",
        ):
            open_file(copy)


def city_scored_at(settings, city: str) -> str | None:
    """When the AI last scored this city (ISO time), for the Home page."""
    return scored_cities(settings.scoring_dir, workflow.step3_category(settings)).get(city)
