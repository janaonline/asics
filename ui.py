"""Shared look and feel for the app: Janaagraha logo, the ASICS header, and small styles."""

from pathlib import Path

import streamlit as st

LOGO = Path(__file__).parent / "assets" / "janaagraha-logo.svg"

CSS = """
<style>
:root { --ink: #110f0f; --muted: #6b645e; --line: #e6e1d9; --surface: #f6f4f0; }
.block-container { max-width: 1120px; padding-top: 2.2rem; }
/* ASICS brand bar, shown at the top of every page */
.asics-bar { display: flex; align-items: baseline; justify-content: space-between;
             flex-wrap: wrap; gap: .4rem 1rem; padding-bottom: .85rem;
             border-bottom: 1px solid var(--line); margin-bottom: 1.6rem; }
.asics-word { font-weight: 800; font-size: 1.7rem; letter-spacing: .34em; color: var(--ink);
              line-height: 1; }
.asics-tag { color: var(--muted); font-size: .82rem; letter-spacing: .04em; }
.asics-kicker { color: var(--muted); font-size: .78rem; font-weight: 600;
                letter-spacing: .12em; text-transform: uppercase; margin-bottom: .2rem; }
.asics-title { font-size: 1.9rem; font-weight: 700; color: var(--ink); line-height: 1.2;
               margin: 0 0 .35rem 0; }
.asics-lede { color: var(--muted); font-size: 1rem; margin: 0 0 1.4rem 0; max-width: 46rem; }
/* numbered step marker used on Home */
.asics-step { display: inline-flex; align-items: center; justify-content: center;
              width: 1.9rem; height: 1.9rem; border-radius: 50%; background: var(--ink);
              color: #fff; font-weight: 700; font-size: .95rem; margin-bottom: .6rem; }
.asics-card-title { font-weight: 700; font-size: 1.05rem; color: var(--ink);
                    margin-bottom: .3rem; }
.asics-card-text { color: var(--muted); font-size: .92rem; min-height: 4.6rem; }
.asics-footer { color: var(--muted); font-size: .75rem; line-height: 1.4; }
</style>
"""


def setup_page_chrome() -> None:
    """Logo in the sidebar and the shared styles. Call once per script run."""
    st.logo(str(LOGO), size="large")
    st.markdown(CSS, unsafe_allow_html=True)


CATEGORY = "Parastatal"  # the category being worked on; set by app.py


def header(title: str, lede: str = "", kicker: str = "") -> None:
    """The ASICS bar, then the page title and a one-line explanation."""
    st.markdown(
        '<div class="asics-bar"><span class="asics-word">ASICS</span>'
        '<span class="asics-tag">Annual Survey of India\'s City-Systems · '
        f"{CATEGORY} assessment</span></div>"
        + (f'<div class="asics-kicker">{kicker}</div>' if kicker else "")
        + f'<div class="asics-title">{title}</div>'
        + (f'<p class="asics-lede">{lede}</p>' if lede else ""),
        unsafe_allow_html=True,
    )


def step_card(number: int, title: str, text: str) -> None:
    st.markdown(
        f'<div class="asics-step">{number}</div>'
        f'<div class="asics-card-title">{title}</div>'
        f'<div class="asics-card-text">{text}</div>',
        unsafe_allow_html=True,
    )


def answer_mode_badge(settings, file_mode=None, what: str = "", note: bool = True) -> None:
    """A small badge with the answer mode: draft (every question gets a draft score and a confidence level,
    reviewers confirm the rest) or strict (a gate that is not met leaves the score blank).

    With no `file_mode` it shows the setting now. With `file_mode` it shows the mode the FILE on screen was made
    in (`what` names it, for example "Step 2 answers"): draft, strict, or unknown for an older file that does not
    say. A warning follows when that is not the setting now."""
    from asics_agent import run_info

    if file_mode is None:
        if str(getattr(settings, "answer_mode", "strict")).strip().lower() == "draft":
            st.markdown(
                ":green-badge[:material/edit_note: Answer mode: draft] "
                "Every question gets a draft score with a confidence label; the Review Queue lists what to check."
            )
        else:
            st.markdown(
                ":gray-badge[:material/lock: Answer mode: strict] "
                "A gate that is not met leaves the score blank."
            )
        return
    mode = run_info.norm_mode(file_mode)
    label = f"{what}: " if what else ""
    if mode == "draft":
        st.markdown(f":green-badge[:material/edit_note: {label}draft]")
    elif mode == "strict":
        st.markdown(f":gray-badge[:material/lock: {label}strict]")
    else:
        st.markdown(f":orange-badge[:material/help: {label}{mode}]")
    if note and (text := run_info.mode_note(mode, getattr(settings, "answer_mode", ""), what or "This file")):
        st.caption(text)


def mode_panel(settings, step2_mode, step3_mode) -> list[str]:
    """Badges for the mode of the Step 2 file and the Step 3 file on screen, and a warning when they and the
    setting now do not match. A side with no file (None) is left out. Returns the warning texts."""
    from asics_agent import run_info

    shown = [(m, w) for m, w in ((step2_mode, "Step 2 answers"), (step3_mode, "Step 3 scoring")) if m is not None]
    if shown:
        row = st.container(horizontal=True)
        for mode, what in shown:
            with row:
                answer_mode_badge(settings, mode, what, note=False)
    warnings = run_info.mode_warnings(step2_mode, step3_mode, getattr(settings, "answer_mode", ""))
    for text in warnings:
        st.warning(text, icon=":material/warning:")
    return warnings


def sidebar_footer() -> None:
    st.sidebar.markdown(
        f'<div class="asics-footer">ASICS · Janaagraha<br>{CATEGORY} assessment tool</div>',
        unsafe_allow_html=True,
    )


@st.dialog("Before you start")
def confirm_cost(estimate, start, what: str = "This run") -> None:
    """Show what a run will probably cost; run `start()` only if the person accepts.
    `estimate` is a costs.Estimate."""
    st.markdown(f"{what} will use about **\\${estimate.usd:,.2f}** of Claude credit.")
    for line in estimate.lines:
        st.caption(line.replace("$", "\\$"))  # a bare $ would start a formula
    for line in getattr(estimate, "extra_lines", []):
        st.caption(":material/add: " + line.replace("$", "\\$"))
    if estimate.first_time:
        st.info(
            "This is a starting estimate: there is no earlier run like this to go by. What "
            "this run really costs is saved and used for the next estimate.",
            icon=":material/info:",
        )
    st.caption(
        "Estimates can be 20–30% off either way. Every run's real cost is on the Costs page."
    )
    st.markdown("**Are you sure you want to proceed?**")
    yes, no = st.columns(2)
    if yes.button("Yes, start", type="primary", icon=":material/play_arrow:", width="stretch"):
        start()
    if no.button("Cancel", width="stretch"):
        st.rerun()
