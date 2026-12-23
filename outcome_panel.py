"""How a finished run is shown: red when no city finished, amber when some did, green only when all did; and, for a city that
stopped with work saved, the free "Build workbook from saved work" button (no model, no fetch, no cost)."""

from pathlib import Path

import streamlit as st

from asics_agent.workbook import is_problem  # noqa: F401  (re-exported for app.py)


def outcome_text(done: int, total: int, problems: list[tuple[str, str]], *, saved: int = 0, spent: float | None = None, noun: str = "city(ies)") -> tuple[str, str]:
    """(level, text): level is "success", "warning" or "error". `problems` = [(city, reason)]."""
    why = "; ".join(f"{name}: {reason}" for name, reason in problems[:3]) + (f" (and {len(problems) - 3} more)" if len(problems) > 3 else "")
    kept = ""
    if saved:
        kept = f" Your work so far is saved ({saved} agency file{'s' if saved != 1 else ''}); the workbook can be built from it for free."
    if spent:
        kept += f" The ${spent:,.2f} already spent is not lost." if saved else ""
    if total and done == total:
        return "success", f"Finished: {done} of {total} {noun} done."
    if done == 0:
        return "error", f"Stopped: 0 of {total} {noun} finished. No workbook was written. {why}.{kept}".replace("..", ".")
    return "warning", f"Partly finished: {done} of {total} {noun} done. Stopped: {why}.{kept}".replace("..", ".")


def show_banner(done: int, total: int, problems, *, saved: int = 0, spent: float | None = None, noun: str = "city(ies)") -> None:
    level, text = outcome_text(done, total, problems, saved=saved, spent=spent, noun=noun)
    icon = {"success": ":material/check_circle:", "warning": ":material/warning:", "error": ":material/error:"}[level]
    getattr(st, level)(text, icon=icon)


def saved_count(workspace) -> int:
    from asics_agent import run_state

    return len(run_state.RunState(workspace).agency_files()) if workspace else 0


def build_button(workspace, key: str) -> None:
    """The free rebuild for one city folder that has saved work."""
    from asics_agent import run_state, step1_output

    if not workspace or not run_state.RunState(workspace).exists():
        return
    st.caption(f":material/save: Saved work in {Path(workspace).name}: {saved_count(workspace)} agency file(s). Building from it costs nothing: no Claude, no Gemini, no fetch.")
    if st.button("Build workbook from saved work", key=f"build-{key}", icon=":material/construction:"):
        try:
            result = step1_output.build_from_saved(workspace)
            note = "" if result["scans_read"] else " Scanned PDFs were not read in this build (marked needs human read)."
            st.success(f"Built {result['path']}.{note}", icon=":material/check_circle:")
            for problem in result["problems"]:
                st.warning(f"A side file was not written: {problem}")
        except Exception as exc:
            st.error(f"Could not build it: {exc}", icon=":material/error:")
