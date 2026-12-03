"""The scores a typed-points question may take, read from its methodology.

A typed-points question has a Points cell that takes any number from 0 to the Max Score (its data
validation), so the template alone does not say which scores make sense. The methodology does, for
most questions: "Score 5: ... Score 2.5: ... Score 0: ...". Two kinds:

  levels  the methodology lists whole-question levels (at least two, one of them 0): the AI's score
          must be one of them, exactly as a person would type it into the cell. Also the totals a
          question made of parts can reach (Part A 5 + Part B 5 give 0 / 5 / 10), when each part lists
          0 and one more level and the tops add up to the Max Score.
  mismatch  a level the methodology lists is ABOVE the Max Score (DPG 4a to 4e: 5 / 2.5 / 0 against a
          Max Score of 2). Nothing is guessed: only the levels that fit (0) are allowed, any other score
          is not written and the row is left for a person with the reason "scale mismatch".
  scaled  the same question with the setting `scale_levels_to_max` on: the levels are scaled in
          proportion to the Max Score (5 to 2, 2.5 to 1, 0 to 0).
  free    the score is built from parts that are added up in a way that does not give fixed totals, or
          the levels are missing or do not fit the Max Score: any number from 0 to the Max Score is
          allowed (the range check only).
"""

import re
from dataclasses import dataclass

from asics_agent.scoring.bands import LEVEL
from asics_agent.scoring.tolerance import SUM_TOLERANCE, close

EPS = 1e-6
_INLINE = re.compile(r"(?<!\d)(?<!\d[.,])(\d+(?:\.\d+)?)\s*[—–]\s")  # "10 — full credit"
_WHERE = re.compile(
    r"\bScore\s+(\d+(?:\.\d+)?)\s*,?\s*(?:where|if|when)\b", re.I
)  # "Score 3.33, if"
_PART = re.compile(r"\bPart\s+([A-Z])\b")  # "Part A: ..." "Part B: ..."
SCALE_MISMATCH = "scale mismatch"  # the reason a row is left for a person
# A top level within this share of the Max Score is the Max Score written loosely (DPG 7c: 3 against 3.33):
# the programme team's rule, so the top level is treated as the Max Score.
TOP_LEVEL_TOLERANCE = 0.12


def _num(value: float) -> str:
    return f"{value:g}"


@dataclass(frozen=True)
class LevelRule:
    kind: str  # "levels" | "free" | "mismatch"
    max_score: float
    levels: tuple[float, ...] = ()  # allowed scores, highest first (kind "levels" or "mismatch")
    listed: tuple[float, ...] = ()  # the levels the methodology lists, as written
    basis: str = ""
    scaled: bool = False  # the levels were scaled to the Max Score (setting scale_levels_to_max)
    parts: bool = False  # the levels are the totals of the question's parts
    alias: tuple[float, float] = ()  # (the top level as the methodology writes it, the Max Score it stands for)

    def allows(self, score: float) -> bool:
        return self.kind == "free" or any(abs(score - v) < EPS for v in self.levels)

    def normalise(self, score: float) -> float:
        """The score as the template takes it: a top level written loosely (3 for a Max Score of 3.33) is the
        Max Score. Any other score is returned unchanged."""
        if self.alias and abs(score - self.alias[0]) < EPS:
            return self.alias[1]
        return score

    @property
    def mismatch(self) -> bool:
        return self.kind == "mismatch"

    def allowed_text(self, sep: str = " / ") -> str:
        return sep.join(_num(v) for v in self.levels)

    @property
    def above_max(self) -> bool:
        return any(v > self.max_score + SUM_TOLERANCE for v in self.listed)

    def describe(self) -> str:
        """For the coverage CSV."""
        listed = " | ".join(_num(v) for v in sorted(self.listed, reverse=True))
        if self.kind == "mismatch":
            return (
                f"scale mismatch: the methodology lists {listed} but the Max Score is "
                f"{_num(self.max_score)}; only {self.allowed_text(' | ')} can be given, any other score "
                "is left for a person (setting scale_levels_to_max scales the levels instead)"
            )
        if self.kind == "levels":
            text = self.allowed_text(" | ")
            if self.scaled:
                text += (
                    f" (scaled from the methodology's {listed} to the Max Score {_num(self.max_score)}; "
                    "setting scale_levels_to_max)"
                )
            elif self.parts:
                text += f" (the totals the parts add up to: {self.basis})"
            return text
        return f"free / partial credit: range check 0 to {_num(self.max_score)} only ({self.basis})"


_SCALE_TO_MAX = False  # the setting scale_levels_to_max: every question
_SCALE_CODES: frozenset[str] = frozenset()  # ... or only these questions (e.g. DPG 4a to 4e)


def _code_key(code) -> str:
    return "".join(str(code).split()).upper()


def set_scale_to_max(on: bool, codes=()) -> None:
    """Switch the setting `scale_levels_to_max` for what is scored from now on: `on` for every question, or
    `codes` for those questions only (a run sets both from its settings; the default is off)."""
    global _SCALE_TO_MAX, _SCALE_CODES
    _SCALE_TO_MAX = bool(on)
    _SCALE_CODES = frozenset(_code_key(c) for c in codes)


def scale_for(settings, code) -> bool:
    """Are the levels of question `code` scaled to its Max Score under these settings?"""
    only = {_code_key(c) for c in getattr(settings, "scale_levels_questions", ())}
    return bool(getattr(settings, "scale_levels_to_max", False)) or _code_key(code) in only


def _levels_in(text: str) -> tuple[float, ...]:
    return tuple(
        sorted(
            {float(v) for v in LEVEL.findall(text) + _INLINE.findall(text) + _WHERE.findall(text)}
        )
    )


def _part_totals(text: str, max_score: float) -> tuple[float, ...] | None:
    """The totals a question of parts can reach, when every part lists 0 and one more level and the
    tops of the parts add up to the Max Score; else None (the parts are then "free")."""
    pieces = re.split(r"\bPart\s+[A-Z]\b", text)[1:]
    if len(pieces) < 2:
        return None
    options = []
    for piece in pieces:
        levels = _levels_in(piece)
        if 0.0 not in levels or len([v for v in levels if v > 0]) != 1:
            return None
        options.append(levels)
    if not close(sum(max(o) for o in options), max_score):
        return None
    totals = {0.0}
    for o in options:
        totals = {round(a + b, 4) for a in totals for b in o}
    return tuple(sorted(totals, reverse=True))


def score_levels(
    methodology: str, max_score: float, scale_to_max: bool | None = None, code: str | None = None
) -> LevelRule:
    """The rule for the points a typed-score question may take. `scale_to_max` None: as the run's setting
    says (set_scale_to_max), for the question `code`."""
    scale = (
        (_SCALE_TO_MAX or (code is not None and _code_key(code) in _SCALE_CODES))
        if scale_to_max is None
        else scale_to_max
    )
    text = methodology or ""
    listed = _levels_in(text)
    parts = sorted(set(_PART.findall(text)))
    if len(parts) >= 2:
        totals = _part_totals(text, max_score)
        if totals:
            return LevelRule(
                "levels",
                max_score,
                totals,
                listed,
                basis=f"Part {' + Part '.join(parts)}",
                parts=True,
            )
        return LevelRule(
            "free",
            max_score,
            listed=listed,
            basis=f"parts are added up: Part {', Part '.join(parts)}",
        )
    if len(listed) < 2 or 0.0 not in listed:
        found = " / ".join(_num(v) for v in listed) or "none"
        return LevelRule(
            "free", max_score, listed=listed, basis=f"levels listed: {found}; need 0 and another"
        )
    top = max(listed)
    if (
        max_score
        and abs(top - max_score) > SUM_TOLERANCE
        and abs(top - max_score) <= TOP_LEVEL_TOLERANCE * max_score
    ):
        levels = {round(v, 4) for v in listed if v != top} | {round(max_score, 4)}
        return LevelRule(
            "levels",
            max_score,
            tuple(sorted(levels, reverse=True)),
            listed,
            basis=f"the top level {_num(top)} is within {TOP_LEVEL_TOLERANCE:.0%} of the Max Score "
            f"{_num(max_score)}, so it is treated as the Max Score",
            alias=(top, round(max_score, 4)),
        )
    if top < max_score - SUM_TOLERANCE:
        return LevelRule(
            "free",
            max_score,
            listed=listed,
            basis=f"top level {_num(top)} is below the Max Score {_num(max_score)}",
        )
    if top > max_score + SUM_TOLERANCE:  # a level the cell cannot take: never guessed
        if scale:
            factor = max_score / top
            return LevelRule(
                "levels",
                max_score,
                tuple(sorted({round(v * factor, 4) for v in listed}, reverse=True)),
                listed,
                basis=f"scaled by {_num(round(factor, 4))}",
                scaled=True,
            )
        fit = tuple(
            sorted({round(v, 4) for v in listed if v <= max_score + SUM_TOLERANCE}, reverse=True)
        )
        return LevelRule(
            "mismatch",
            max_score,
            fit,
            listed,
            basis=f"the top level {_num(top)} is above the Max Score {_num(max_score)}",
        )
    return LevelRule(
        "levels", max_score, tuple(sorted({round(v, 4) for v in listed}, reverse=True)), listed, ""
    )
