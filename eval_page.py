"""Eval · how well does the AI match the people, strict and draft side by side. Free: no model call.

The same numbers as scripts/eval_report.py, without Excel: coverage, agreement, false zeros, the share a person
must check and the average error, by confidence label, city, section and step. Pick the strict run and the draft
run to compare. "Run the report" also writes scoring/<year>/evals/eval_results_<date>.xlsx, as the script does.
"""

from datetime import datetime

import pandas as pd
import streamlit as st

from asics_agent import eval_view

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
    return pd.DataFrame(table)[list(COLUMNS)].rename(columns=COLUMNS)


def render(settings, open_file=None) -> None:
    st.markdown("#### Eval")
    st.caption(
        "How the AI's scores match the people's, on the eval set (data/eval_set.yaml). **Strict** is a run made before "
        "draft mode; **draft** is a draft-mode run. Free: it reads files that already exist. "
        "Bengaluru and Bhubaneswar are easier than a new city (the people's links were added to their Citation Sheets)."
    )
    cities = ["Bengaluru", "Bhubaneswar"]
    runs = {c: eval_view.answers_runs(settings.outputs_dir, c) for c in cities}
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
                    c, options, format_func=lambda r: f"{r['id']}", key=f"eval_{mode}_{c}"
                )
                chosen[mode][c] = pick
    sets = eval_view.history_sets(settings.scoring_dir, settings.scoring_code)
    strict_ai: list = []
    if sets:
        stamp = st.selectbox(
            "Strict Step 3 files (saved copy of the AI scoring files, by date)",
            list(sets),
            key="eval_strict_ai",
        )
        strict_ai = sets[stamp]
    if not st.button("Run the report", type="primary", key="eval_run"):
        st.caption(
            "Press Run the report to read the files, show the tables and write the Excel report (about a minute)."
        )
        return
    target = settings.scoring_dir / "evals" / f"eval_results_{datetime.now():%Y%m%d}.xlsx"
    with st.spinner("Running the report (no model call)…"):
        result = eval_view.compute(
            settings,
            strict_runs=chosen["strict"],
            draft_runs=chosen["draft"],
            strict_ai=strict_ai or None,
            write_to=target,
        )
    st.success(f"Done. The Excel report is {result['excel']}.")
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
    st.caption(
        f"Generated {datetime.now():%d %b %Y %H:%M}. Average error is over the rows the AI scored."
    )
