"""Checks that an answer or a score follows the question's Detailed Methodology.

The Detailed Methodology is the rule. Skill and memory files are help only. These helpers do the
small checks that can be done in code; a doubt becomes a CONFIRM note, never a silent change.
"""

import re

from asics_agent.scoring.score_levels import _PART, EPS, score_levels


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def is_placeholder(methodology: str) -> bool:
    """True when the methodology is only a note (DPG 4: "scoring ... not undertaken ... awaiting
    support from the state teams"): there is no rule to apply."""
    text = _text(methodology)
    if not re.match(r"^\[?\s*note\s*:", text, re.I) or len(text) > 700:
        return False
    return not score_levels(text, 1.0).listed


def placeholder_reason(code: str) -> str:
    return (
        f"The methodology for {code} is only a placeholder note, with no scoring rule, so there "
        "is nothing to apply. Left for a person."
    )


def scale_line(max_score: float | None, methodology: str, scale_to_max: bool) -> str:
    """What Step 2's model is told about the scale of a question whose levels do not fit its Max Score
    (or that is made of parts), else "". The check in code is score_levels.score_levels."""
    if not max_score:
        return ""
    rule = score_levels(methodology or "", max_score, scale_to_max)
    listed = " / ".join(f"{v:g}" for v in sorted(rule.listed, reverse=True))
    if rule.mismatch:
        return (
            f"SCALE MISMATCH: the methodology lists the levels {listed} but this question's Max Score is "
            f"{max_score:g}, so none of them above 0 can be given. Do not give a score above 0: leave "
            "proposed_score empty so a person decides (a 0 only if the zero rule allows it).\n"
        )
    if rule.scaled:
        return (
            f"SCALE: the methodology's levels ({listed}) are above this question's Max Score of "
            f"{max_score:g}, so they are scaled in proportion to it. Give proposed_score as exactly one "
            f"of {rule.allowed_text()}.\n"
        )
    if rule.parts:
        return (
            f"SCORE LEVELS: the score is the total of the parts ({rule.basis}); give proposed_score as "
            f"exactly one of {rule.allowed_text()}.\n"
        )
    return ""


def band_problem(methodology: str, max_score: float | None, band: str) -> str | None:
    """Why a BAND (the methodology level or part an answer says it supports) does not match the
    methodology, or None. Only clear mismatches are reported: an empty, "?" or descriptive band
    (no number) is not checked."""
    band = _text(band)
    if not band or band.strip("?- ").casefold() in {"", "n/a", "na", "none"}:
        return None
    parts = sorted(set(_PART.findall(methodology or "")))
    if len(parts) >= 2:
        if not re.search(r"part|\(?[a-d]\)|\b[A-D]\s*[:=-]", band, re.I):
            return (
                f'BAND "{band[:40].rstrip()}" does not say which part of the methodology it rests on '
                f"(Part {', Part '.join(parts)})."
            )
        return None
    if not max_score:
        return None
    rule = score_levels(methodology or "", max_score)
    if rule.kind != "levels":
        return None
    # The band is short ("2.5", "Score 2.5", "10 - ULG approval"); only its leading number counts,
    # so figures in any prose after it cannot match by accident.
    lead = re.match(r"\W*(?:score|level|band)?\W*(\d+(?:\.\d+)?)", band, re.I)
    if lead is None:
        return None
    numbers = [float(lead.group(1))]
    known = [*rule.listed, *rule.levels]
    if any(abs(n - k) < EPS for n in numbers for k in known):
        return None
    shown = " / ".join(f"{v:g}" for v in sorted(set(rule.listed), reverse=True))
    return f'BAND "{lead.group(1)}" is not a level of the methodology (levels: {shown}).'
