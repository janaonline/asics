"""Eval · how well does the AI match the people, strict and draft side by side. Free: no model call.

The same numbers as scripts/eval_report.py, without Excel: coverage, agreement, false zeros, the share a person
must check and the average error, by confidence label, city, section and step. Pick the strict run and the draft
run to compare. "Run the report" also writes scoring/<year>/evals/eval_results_<date>.xlsx, as the script does.
"""

from datetime import datetime

import pandas as pd
import streamlit as st

from asics_agent import eval_view
from asics_agent.frames import arrow_safe

COLUMNS = {
    "level": "Level",
    "group": "Group",
    "rows": "Rows",
    "coverage": "Coverage",
    "agreement": "Agreement",
    "false_zeros": "False zeros",
    "review_share": "Share to check",
    "after_review": "After review",
    "mean_abs": "Average error",
    "mean_signed": "Signed error (AI - person)",
}


def _frame(table: list[dict]) -> pd.DataFrame:
    return arrow_safe(pd.DataFrame(table)[list(COLUMNS)].rename(columns=COLUMNS))


def render(settings, open_file=None) -> None:
    st.markdown("#### Eval")
    st.caption(
        "How the AI's scores match the people's, on the eval set (data/eval_set.yaml). **Strict** is a run made before "
        "draft mode; **draft** is a draft-mode run. Free: it reads files that already exist. "
        "Bengaluru and Bhubaneswar are easier than a new city (the people's links were added to their Citation Sheets)."
    )
    cities = ["Bengaluru", "Bhubaneswar"]
    runs = {c: eval_view.answers_runs(settings.outputs_dir, c) for c in cities}
    with st.expander("Step 1 by city only (no Step 2 answers needed)"):
        st.caption(
            "Reads the Sources workbooks in the outputs folder now in use (a clean test run in a scratch folder works)."
        )
        if st.button("Show Step 1 by city", key="eval-step1-only"):
            st.session_state["eval_step1"] = eval_view.step1_only(settings)
        _step1(st.session_state.get("eval_step1") or [])
    if not any(runs.values()):
        st.info("No Step 2 answers found yet.")
        return
    left, right = st.columns(2)
    chosen: dict[str, dict] = {"strict": {}, "draft": {}}
    for mode, col in ((eval_view.STRICT, left), (eval_view.DRAFT, right)):
        with col:
            st.markdown(f"**{mode.title()} run**")
            for c in cities:
                options = [r for r in runs[c] if r["mode"] == mode]
                if not options:
                    st.caption(f"{c}: no {mode} run")
                    continue
                pick = st.selectbox(
                    c,
                    options,
                    format_func=lambda r: (
                        f"{r['id']}"
                        + (" (mode not recorded: unknown)" if r["file_mode"] == "unknown" else "")
                    ),
                    key=f"eval_{mode}_{c}",
                )
                chosen[mode][c] = pick
    _mode_warnings(settings, chosen)
    sets = eval_view.history_sets(settings.scoring_dir, settings.scoring_code)
    strict_ai: list = []
    if sets:
        stamp = st.selectbox(
            "Strict Step 3 files (saved copy of the AI scoring files, by date)",
            list(sets),
            key="eval_strict_ai",
        )
        strict_ai = sets[stamp]
    if st.button("Run the report", type="primary", key="eval_run"):
        target = settings.scoring_dir / "evals" / f"eval_results_{datetime.now():%Y%m%d}.xlsx"
        with st.spinner("Running the report (no model call)…"):
            st.session_state["eval_result"] = eval_view.compute(
                settings,
                strict_runs=chosen["strict"],
                draft_runs=chosen["draft"],
                strict_ai=strict_ai or None,
                write_to=target,
            )
            st.session_state["eval_at"] = datetime.now()
    result = st.session_state.get("eval_result")
    if result is None:
        st.caption(
            "Press Run the report to read the files, show the tables and write the Excel report (about a minute)."
        )
        return
    st.success(f"Done. The Excel report is {result['excel']}.")
    _headline(result.get("citation_coverage"))
    _step1(result.get("step1_report") or [])
    tables, rows_tab, citations_tab = st.tabs(["Numbers", "Rows", "Citations"])
    with tables:
        _numbers(result)
    with rows_tab:
        _rows(result.get("row_view") or [])
    with citations_tab:
        _citations(result.get("citation_view") or [])
    when = st.session_state.get("eval_at") or datetime.now()
    st.caption(f"Generated {when:%d %b %Y %H:%M}. Average error is over the rows the AI scored.")


def _headline(cov: dict | None) -> None:
    """Citation coverage: the links people cited that are in the Citation Sheet and usable."""
    if not cov:
        return
    st.markdown(
        "**Citation coverage**: links people cited that are in the Citation Sheet and usable (Verified, marked for use)"
    )
    a, b, c = st.columns(3)
    n = cov["links"]
    a.metric("Found by the app alone", f"{cov['app_alone']} of {n}")
    b.metric("With the team's links added", f"{cov['with_team']} of {n}")
    c.metric("Not captured", f"{cov['not_captured']} of {n}")
    st.caption(
        f"{cov['in_sheet']} of {n} cited links are in the sheet at all. One link is counted once per city and agency, "
        "however many questions cite it."
    )


def _step1(groups: list[dict]) -> None:
    """Step 1 by city: DEV and TEST apart. The overall citation coverage above is unchanged."""
    if not groups:
        return
    st.markdown("**Step 1 by city** (finding links)")
    cols = st.columns(len(groups))
    for col, g in zip(cols, groups, strict=True):
        c = g["capture"]
        with col:
            st.markdown(f"{g['group']} · {g['rows']} rows")
            st.metric("Team links found", f"{c['exact'] + c['soft']} of {c['links']}")
            st.caption(
                f"{c['exact']} same address · {c['soft']} soft match (same site and page type, or the same "
                f"document at another address) · {c['not_found']} not found"
            )
            st.caption(f"Home page correct: {g['home_right']} (evaluation only)")
            st.dataframe(
                pd.DataFrame({"Stage": list(g["stages"]), "Link uses": list(g["stages"].values())}),
                hide_index=True,
            )
            st.dataframe(arrow_safe(pd.DataFrame(g["homes"])), hide_index=True)
    st.caption(
        "The expected domains (data/eval_expected_sites.yaml) are for this report only: Step 1 never reads them."
    )


def _numbers(result: dict) -> None:
    for step in ("Step 2", "Step 3"):
        st.markdown(f"##### {step}")
        a, b = st.columns(2)
        for mode, col in ((eval_view.STRICT, a), (eval_view.DRAFT, b)):
            with col:
                st.markdown(f"**{mode.title()}**")
                table = result[mode].get(step)
                if table:
                    st.dataframe(_frame(table), hide_index=True)
                else:
                    st.caption("No numbers for this side.")


def _download(frame: pd.DataFrame, name: str, key: str) -> None:
    st.download_button(
        "Download as CSV",
        frame.to_csv(index=False).encode("utf-8-sig"),
        file_name=name,
        mime="text/csv",
        key=key,
    )


def _rows(table: list[dict]) -> None:
    """One row per human-scored question, with filters and a download."""
    if not table:
        st.caption("No rows.")
        return
    frame = pd.DataFrame(table)
    a, b, c, d = st.columns(4)
    city = a.multiselect("City", sorted(frame["City"].unique()), key="eval_f_city")
    section = b.multiselect("Section", sorted(frame["Section"].unique()), key="eval_f_section")
    match = c.multiselect("Match", ["Yes", "No", "(AI left it blank)"], key="eval_f_match")
    conf = d.multiselect(
        "Confidence", ["High", "Medium", "Needs confirmation", "(none)"], key="eval_f_conf"
    )
    if city:
        frame = frame[frame["City"].isin(city)]
    if section:
        frame = frame[frame["Section"].isin(section)]
    if match:
        frame = frame[frame["Match"].replace("", "(AI left it blank)").isin(match)]
    if conf:
        frame = frame[frame["Confidence"].replace("", "(none)").isin(conf)]
    st.caption(
        f"{len(frame)} of {len(table)} rows. Match compares the person with Step 3 (Step 2 where Step 3 is blank)."
    )
    st.dataframe(arrow_safe(frame), hide_index=True, height=420)
    _download(frame, "eval_rows.csv", "eval_dl_rows")


def _citations(table: list[dict]) -> None:
    """One row per cited link: how far it got and why it stopped."""
    if not table:
        st.caption("No cited links.")
        return
    frame = pd.DataFrame(table)
    a, b = st.columns(2)
    city = a.multiselect("City", sorted(frame["City"].unique()), key="eval_c_city")
    reason = b.multiselect("Reason", sorted(frame["Reason"].unique()), key="eval_c_reason")
    if city:
        frame = frame[frame["City"].isin(city)]
    if reason:
        frame = frame[frame["Reason"].isin(reason)]
    st.caption(f"{len(frame)} of {len(table)} cited links (one row per question and link).")
    st.dataframe(arrow_safe(frame), hide_index=True, height=420)
    _download(frame, "eval_citations.csv", "eval_dl_citations")


def _mode_warnings(settings, chosen: dict) -> None:
    """A warning when a chosen draft run, the AI scoring files and the setting now are not in the same mode.
    (A strict run next to a draft run is what this page is for, so strict picks are not checked.)"""
    from asics_agent import run_info
    from asics_agent.scoring import compare_run
    from asics_agent.scoring.template_fill import read_info

    ais = compare_run.ai_files(settings, compare_run.DRAFT) if settings.scoring_templates else []
    step3 = run_info.combine_modes([run_info.step3_mode(read_info(p)) for p in ais])
    for city, pick in chosen.get("draft", {}).items():
        for note in run_info.mode_warnings(pick["file_mode"], step3, settings.answer_mode):
            st.warning(f"{city}: {note}", icon=":material/warning:")
    for city, pick in chosen.get("strict", {}).items():
        if pick["file_mode"] == run_info.UNKNOWN:
            st.caption(f"{city}: the strict run you picked does not record its mode (unknown).")
