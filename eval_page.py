"""Eval · how well did a run match the people? One city, one run, three sections. Free: reads files, no model call.

Pick a City, then a Run (a plain name: date, mode, normal or clean test run). Then three sections, each with
one headline number, a table by question, filters and an Excel download:
  1. Citations (Step 1 only): the AI's citations against the links people cited.
  2. Answers (needs Step 2): the AI's answer next to the person's, with a free ROUGH match flag.
  3. Scores (needs Step 2 scores): the AI's score against the person's, with the difference.
"Compare with another run" puts two runs of the same city side by side. The page never writes into scoring/.
The eval set (data/eval_set.yaml) and the expected sites are for this page only: Step 1 never reads them.
"""

import pandas as pd
import streamlit as st

from asics_agent import eval_runs, eval_view
from asics_agent.frames import arrow_safe

CITIES = ["Bengaluru", "Bhubaneswar"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

NORMAL_NOTE = (
    "Normal run: the AI started from the team's links. A link the team supplied counts as present, not as found, "
    "so this run cannot show whether the AI can discover links; its answers and scores are easier than for a new city."
)
CLEAN_NOTE = "Clean test run: the AI started with none of the team's links, so Step 1 results are what it found on its own."
DEV_TEST_NOTE = (
    "**DEV and TEST mean two things here.** (1) The **split** column of the eval set: each city's rows are split "
    "50/50 into dev (may be used for tuning) and test (sealed, never tuned on). (2) The **Step 1 report** below keeps "
    "its older labels: DEV = all Bengaluru rows, TEST = only the test rows of Bhubaneswar. This page works per city "
    "and uses all of that city's rows; the Split column lets you filter by meaning (1)."
)


def _cached(name: str, run, build):
    """Compute a section once per (city, run, file times) and keep it for the session."""
    store = st.session_state.setdefault("eval_cache", {})
    key = (name, run.city, run.key, eval_runs._mtime(run.sources_book), eval_runs._mtime(run.answers_book))
    if key not in store:
        store[key] = build()
    return store[key]


# -- building a section (only when it is opened) -----------------------------------------------------------
def _build_citations(run, settings):
    rows = eval_view.eval_rows(run.city)
    rd = eval_runs.load_run(run)
    out = eval_view.citations_section(rows, rd)
    adv = eval_view.step1_advanced(rows, rd, run.city)
    out["homes"] = [h for g in adv for h in g["homes"]]
    return out


def _build_answers(run, settings):
    from asics_agent.scoring import compare_run

    rows = eval_view.eval_rows(run.city)
    rd = eval_runs.load_run(run)
    humans = eval_runs.human_answers(compare_run.human_files(settings))
    return eval_view.answers_section(rows, rd, humans)


def _build_scores(run, settings):
    from asics_agent.categories import load_bank

    rows = eval_view.eval_rows(run.city)
    rd = eval_runs.load_run(run)
    levels = eval_view.band_levels(load_bank(settings)[0])
    step3 = eval_view.step3_scores(settings) if run.kind == eval_runs.LIVE else None
    return eval_view.scores_section(rows, rd, levels, step3)


def _n_of(n: int, total: int) -> str:
    return f"{n} of {total} ({100 * n / total:.0f}%)" if total else "-"


def _head_citations(d: dict) -> list[tuple[str, str]]:
    h = d["headline"]
    return [
        ("Human citations covered, with the team's links", _n_of(h["with_team"], h["links"])),
        ("Human citations covered, with the team's links, including slug-tolerant", _n_of(h["with_team_incl_slug"], h["links"])),
        ("Human citations covered, by the AI alone", _n_of(h["ai_alone"], h["links"])),
        ("Human citations covered, by the AI alone, including slug-tolerant", _n_of(h["ai_alone_incl_slug"], h["links"])),
        ("Not found (by the AI alone)", str(h["counts_ai"][eval_view.NOT_FOUND])),
        ("Same site, different page (by the AI alone, not counted)", str(h["counts_ai"][eval_view.SITE])),
    ]


def _head_answers(d: dict) -> list[tuple[str, str]]:
    h = d["headline"]
    return [
        ("Rough match, for the reviewer to check", _n_of(h["rough_match"], h["comparable"])),
        ("Partly / Differs", f"{h['partly']} / {h['differs']}"),
        ("Can't compare", f"{h['cant_compare']} of {h['questions']}"),
    ]


def _head_scores(d: dict) -> list[tuple[str, str]]:
    h = d["headline"]
    out = [
        ("Exact match", _n_of(h["exact"], h["scored"])),
        ("Within one band", _n_of(h["within_one"], h["scored"])),
        ("AI left it blank", f"{h['blank']} of {h['questions']}"),
    ]
    if d.get("step3"):
        s = d["step3"]
        out += [
            ("Step 3 (current files): exact", _n_of(s["exact"], s["scored"])),
            ("Step 3 (current files): within one band", _n_of(s["within_one"], s["scored"])),
        ]
    return out


SECTIONS = {
    "citations": {
        "title": "1 · Citations (Step 1 only)",
        "help": "The AI's citations against the links people cited, per question. Covered = same address or the same "
        "document / a close match. A page on the same site that is not the cited page is shown but not counted.",
        "needs": lambda r: r.has_step1,
        "needs_text": "This run has no Sources workbook, so there are no citations to compare.",
        "build": _build_citations,
        "head": _head_citations,
        "keys": ("Agency", "Question", "Human link"),
        "values": ("With the team's links", "By the AI alone"),
        "filter": "With the team's links",
        "filter_label": "Match type",
    },
    "answers": {
        "title": "2 · Answers (needs Step 2)",
        "help": "The AI's answer next to the person's. The match is a free, ROUGH check of facts (numbers, dates, Acts, "
        "provisions), for the reviewer to check. It is not an accuracy number. A person's comment says why a score "
        "was given; the AI's answer says what it found, so they are worded differently.",
        "needs": lambda r: r.has_step2,
        "needs_text": "This run has no Step 2 answers yet.",
        "build": _build_answers,
        "head": _head_answers,
        "keys": ("Agency", "Question"),
        "values": ("Rough match", "AI answer"),
        "filter": "Rough match",
        "filter_label": "Rough match",
    },
    "scores": {
        "title": "3 · Scores (needs Step 2 scores)",
        "help": "The AI's proposed score against the person's score. Step 3 files are not saved per run, so the run's "
        "own Step 2 proposed score is used; for a live run the current Step 3 files are shown beside it.",
        "needs": lambda r: r.has_step2,
        "needs_text": "This run has no Step 2 answers yet, so there are no AI scores.",
        "build": _build_scores,
        "head": _head_scores,
        "keys": ("Agency", "Question"),
        "values": ("AI score (Step 2)", "Result"),
        "filter": "Result",
        "filter_label": "Result",
    },
}


def _filters(frame: pd.DataFrame, name: str, spec: dict, key: str) -> pd.DataFrame:
    a, b, c = st.columns(3)
    agency = a.multiselect("Agency", sorted(frame["Agency"].unique()), key=f"{key}_agency")
    section = b.multiselect("Section", sorted(frame["Section"].unique()), key=f"{key}_section")
    pick_col = spec["filter"]
    shown = sorted({str(x) for x in frame[pick_col].dropna().unique()}) if pick_col in frame else []
    pick = c.multiselect(spec["filter_label"], shown, key=f"{key}_pick")
    d = st.columns(1)[0]
    split = d.multiselect(
        "Split (eval set: dev for tuning, test sealed)",
        sorted(frame["Split (eval set)"].unique()),
        key=f"{key}_split",
    )
    if agency:
        frame = frame[frame["Agency"].isin(agency)]
    if section:
        frame = frame[frame["Section"].isin(section)]
    if split:
        frame = frame[frame["Split (eval set)"].isin(split)]
    if pick:
        frame = frame[frame[pick_col].astype(str).isin(pick)]
    return frame


def _tables_for_download(name: str, data: dict) -> dict:
    if name == "citations":
        return {
            "By question": data["table"],
            "By agency": data["by_agency"],
            "AI found extra": data["extras"],
            "Home page": data["homes"],
        }
    return {"By question": data["table"]}


def _download(name: str, data: dict, run, key: str) -> None:
    st.download_button(
        "Download as Excel",
        eval_view.to_xlsx(_tables_for_download(name, data)),
        file_name=f"eval_{name}_{run.city}_{run.key.split(':')[0]}.xlsx".replace(" ", "_"),
        mime=XLSX,
        key=key,
    )


def _single(name: str, spec: dict, data: dict, run) -> None:
    for col, (label, value) in zip(st.columns(len(spec["head"](data))), spec["head"](data), strict=True):
        col.metric(label, value)
    if name == "answers":
        thin = data["no_human_answer_sections"]
        st.caption(
            "Human answers on file, by section: "
            + ", ".join(f"{k} {v}" for k, v in data["human_on_file"].items())
            + ". Rough match, for the reviewer to check: not an accuracy number."
        )
        if thin:
            st.warning(f"No human answer on file for most of section {', '.join(thin)}: those rows are not compared.")
    if name == "citations":
        t1, t2, t3, t4 = st.tabs(["By question", "By agency", "AI found extra", "Home page"])
        frame = pd.DataFrame(data["table"])
        with t1:
            if frame.empty:
                st.caption("No cited links for this city.")
            else:
                shown = _filters(frame, name, spec, f"eval_{name}")
                st.caption(f"{len(shown)} of {len(frame)} cited links (one row per question and link).")
                st.dataframe(arrow_safe(shown), hide_index=True, height=380)
        with t2:
            st.dataframe(arrow_safe(pd.DataFrame(data["by_agency"])), hide_index=True)
        with t3:
            st.caption(
                f"{len(data['extras'])} usable link(s) the app found that no person cited. "
                "Not wrong, just unconfirmed: nobody cited them."
            )
            if data["extras"]:
                st.dataframe(arrow_safe(pd.DataFrame(data["extras"])), hide_index=True, height=300)
        with t4:
            st.caption("Right home page? (expected domains come from the evaluation list; Step 1 never reads it)")
            st.dataframe(arrow_safe(pd.DataFrame(data["homes"])), hide_index=True)
    else:
        frame = pd.DataFrame(data["table"])
        shown = _filters(frame, name, spec, f"eval_{name}")
        st.caption(f"{len(shown)} of {len(frame)} questions.")
        st.dataframe(arrow_safe(shown), hide_index=True, height=420)
    _download(name, data, run, f"eval_dl_{name}")


def _compare(name: str, spec: dict, a: dict, b: dict, run_a, run_b) -> None:
    ha, hb = spec["head"](a), spec["head"](b)
    st.dataframe(
        pd.DataFrame(
            {"Measure": [x[0] for x in ha], "Run A": [x[1] for x in ha], "Run B": [x[1] for x in hb]}
        ),
        hide_index=True,
    )
    both = eval_view.side_by_side(a["table"], b["table"], spec["keys"], spec["values"])
    if not both:
        st.caption("No rows.")
        return
    frame = pd.DataFrame(both)
    only = st.checkbox("Only rows that changed", key=f"eval_changed_{name}")
    if only:
        frame = frame[frame["Changed"] == "Yes"]
    st.caption(f"{len(frame)} of {len(both)} rows. A = {run_a.label}. B = {run_b.label}.")
    st.dataframe(arrow_safe(frame), hide_index=True, height=420)
    st.download_button(
        "Download the comparison as Excel",
        eval_view.to_xlsx({"A and B": both}),
        file_name=f"eval_{name}_{run_a.city}_compare.xlsx",
        mime=XLSX,
        key=f"eval_dl_cmp_{name}",
    )


def _section(name: str, settings, run_a, run_b) -> None:
    spec = SECTIONS[name]
    st.markdown(f"##### {spec['title']}")
    st.caption(spec["help"])
    if not st.toggle("Show this section", key=f"eval_show_{name}"):
        return
    runs = [r for r in (run_a, run_b) if r is not None]
    missing = [r for r in runs if not spec["needs"](r)]
    if missing:
        for r in missing:
            st.info(f"{spec['needs_text']} ({r.label})", icon=":material/hourglass_empty:")
        return
    with st.spinner("Reading the files (no model call)…"):
        a = _cached(name, run_a, lambda: spec["build"](run_a, settings))
        b = _cached(name, run_b, lambda: spec["build"](run_b, settings)) if run_b else None
    if b is None:
        _single(name, spec, a, run_a)
    else:
        _compare(name, spec, a, b, run_a, run_b)


def _run_label(run) -> None:
    st.markdown(
        f":gray-badge[{run.mode_name}] :gray-badge[{eval_runs.clean_name(run.clean)}]"
        + ("" if run.has_step2 else " :orange-badge[Step 1 only]")
        + (" :red-badge[incomplete]" if getattr(run, "incomplete", False) else "")
    )
    st.caption(CLEAN_NOTE if run.clean else NORMAL_NOTE)
    if run.kind == eval_runs.CLEAN:  # read from that run's own folder; nothing is written
        st.caption(eval_runs.cost_and_time(run))


def _advanced(runs: list) -> None:
    with st.expander("Advanced"):
        st.info(DEV_TEST_NOTE)
        if not st.toggle("Load the earlier Step 1 report and the download", key="eval_adv_load"):
            return
        for r in runs:
            if not r.has_step1:
                continue
            adv = _cached(
                "advanced",
                r,
                lambda r=r: eval_view.step1_advanced(
                    eval_view.eval_rows(r.city), eval_runs.load_run(r), r.city
                ),
            )
            st.markdown(f"**Earlier Step 1 report** · {r.label}")
            for g in adv:
                c = g["capture"]
                st.caption(
                    f"{g['group']} · {g['rows']} rows · {c['links']} cited links: {c['exact']} same address (usable) · "
                    f"{c['soft']} soft match (same document at another address, or same site and page type) · "
                    f"{c['not_found']} not found."
                )
                st.dataframe(
                    pd.DataFrame({"Stage": list(g["stages"]), "Link uses": list(g["stages"].values())}),
                    hide_index=True,
                )
        st.caption("Soft match here is the earlier report's total, kept so the new numbers can be reconciled with it.")
        everything: dict = {}
        for r in runs:
            if r.has_step1:
                everything[f"Citations {r.key.split(':')[0]}"[:31]] = _cached(
                    "citations", r, lambda r=r: _build_citations(r, None)
                )["table"]
        if everything:
            st.download_button(
                "Download the citations of the chosen run(s) as Excel",
                eval_view.to_xlsx(everything),
                file_name="eval_citations.xlsx",
                mime=XLSX,
                key="eval_dl_adv",
            )


def render(settings, open_file=None) -> None:
    st.markdown("#### Eval")
    st.caption(
        "How a run matches what the people did, one city at a time. Free: it reads files that already exist and "
        "never writes into scoring/. Bengaluru and Bhubaneswar are easier than a new city (the people's links were "
        "added to their Citation Sheets)."
    )
    city = st.selectbox("City", CITIES, key="eval_city")
    runs = eval_runs.list_runs(settings, city)
    if not runs:
        st.info(f"No runs found for {city} yet.")
        return
    run_a = st.selectbox("Run", runs, format_func=lambda r: r.label, key=f"eval_run_{city}")
    _run_label(run_a)
    run_b = None
    others = [r for r in runs if r.key != run_a.key]
    if others and st.checkbox("Compare with another run of this city (before and after)", key="eval_compare"):
        run_b = st.selectbox(
            "Run B", others, format_func=lambda r: r.label, key=f"eval_run_b_{city}"
        )
        _run_label(run_b)
        st.caption("Run A is the run chosen above.")
    for name in SECTIONS:
        _section(name, settings, run_a, run_b)
    _advanced([r for r in (run_a, run_b) if r is not None])
