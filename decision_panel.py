"""The portal's decision-tool tick, its cost lines, the hidden key box and the key status (used by app.py in both places a
Step 1 run can be started). The key is held in this program's memory only (asics_agent/decision_key.py): it is never
written to a file, a log or the workbook, and it is never shown again once it is typed."""

import streamlit as st

from asics_agent import decision_key
from asics_agent.crawl import page_decisions
from asics_agent.run_options import RunOptions

TICK = "Use the decision tool (needs the Gemini key)"
WHAT_IT_DOES = (
    "Instead of the old rules, Google's Gemini reads every page the deep crawl found and says which pages hold what each "
    "question needs; only those pages go to Claude's source assessor and into the Citation Sheet."
)


def _keep_key(box: str) -> None:
    decision_key.set_key(st.session_state.get(box, ""))
    st.session_state[box] = ""  # the typed text does not stay on the page or in the session


def _forget_key() -> None:
    decision_key.clear()


def key_box(prefix: str) -> None:
    """The hidden box, the 'keep' and 'forget' buttons and the status line ('Gemini key set: yes/no', never the key)."""
    box = f"{prefix}_gemini_key"
    st.text_input(
        "Gemini key (hidden; kept in memory only until you close the app)",
        type="password",
        key=box,
        autocomplete="off",
        help="Paste the key and press the button. It is not saved anywhere: not in a file, the workbook, the usage page or "
        "any message. Close the app and it is gone.",
    )
    keep, forget = st.columns(2)
    keep.button("Keep the key for this session", key=f"{prefix}_keep_key", on_click=_keep_key, args=(box,), width="stretch")
    forget.button("Forget the key", key=f"{prefix}_forget_key", on_click=_forget_key, width="stretch")
    icon = ":material/key:" if decision_key.status() != "none" else ":material/key_off:"
    st.caption(f"{icon} {decision_key.status_text()}")


def render(settings, *, deep_on: bool, agencies: int, prefix: str) -> tuple[bool | None, list[str]]:
    """Draw the tick (only usable with the deep crawl ticked). Returns (the value for RunOptions.site_decisions, the problems
    that must stop the run from starting). Off: (None, [])."""
    on = st.checkbox(
        TICK,
        value=False,
        key=f"{prefix}_site_decisions",
        disabled=not deep_on,
        help=WHAT_IT_DOES + " Off by default. It needs the deep crawl ticked above.",
    )
    st.caption(WHAT_IT_DOES)
    if not deep_on:
        st.caption("Tick the deep crawl first: the decision tool works on the pages that crawl reads.")
        return None, []
    if not on:
        return None, []
    on_settings = _on(settings)
    cost = page_decisions.expected_cost(on_settings, max(agencies, 1))
    st.caption(
        f":material/payments: Estimate for the decision calls: about ${cost['expected_per_agency_usd']:,.2f} per agency "
        f"(about ${cost['expected_usd']:,.2f} for {agencies or 1} agency(ies)). Hard stops: ${cost['stop_agency_usd']:,.2f} "
        f"per agency and ${cost['stop_run_usd']:,.2f} per run. The source assessor on the kept pages: up to "
        f"${cost['assessor_stop_agency_usd']:,.2f} per agency, ${cost['assessor_stop_run_usd']:,.2f} per run."
    )
    key_box(prefix)
    problems = page_decisions.run_blockers(on_settings, RunOptions(site_decisions=True))
    for problem in problems:
        st.error(problem, icon=":material/block:")
    return True, problems


def _on(settings):
    import dataclasses

    return dataclasses.replace(settings, site_decisions=True)
