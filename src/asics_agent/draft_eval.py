"""How well does draft mode do? Coverage, agreement, false zeros and the share a person must check, by confidence
level, city, section and step, plus the agreement "after review" (every Needs confirmation row replaced by the
person's score: what a reviewed result looks like). Pure functions over rows already read: no file, no model.

An `Item` is one question for one agency with the golden score (a person's, or a reviewer's final score from the
reviews file), the AI's draft score (None when it left the row blank) and the confidence level it carried.

    coverage      rows with a draft score, of all rows
    agreement     draft scores within the tolerance of the golden score, of the rows with a draft score
    false zeros   draft 0 where the golden score is above 0
    review share  rows a person must check (Needs confirmation, a Medium zero, or no draft score at all), of all rows
    after review  of the rows the pipeline handles (a draft score, or Needs confirmation without one), the share
                  that is right once every Needs confirmation row carries the person's score

`simulate` is the free version of draft mode: it applies the rules to the facts of an existing run (the 25 Nov
answers) with no model call. The rules are the ones in draft_mode.confidence; nothing is tuned.
"""

from dataclasses import dataclass

from asics_agent import draft_mode as dm
from asics_agent.scoring.tolerance import close

LEFT = "Left for a person"
BENCHMARK = "benchmark"
NO_ZERO = "no zero condition"


@dataclass
class Item:
    city: str
    section: str
    step: str  # "Step 2" | "Step 3" | "Simulation"
    golden: float
    score: float | None
    level: str = ""  # High | Medium | Needs confirmation | "" (no confidence: a strict row)
    unit: str = ""
    code: str = ""
    split: str = ""

    @property
    def drafted(self) -> bool:
        return self.score is not None

    @property
    def agrees(self) -> bool:
        return self.drafted and close(self.score, self.golden)

    @property
    def false_zero(self) -> bool:
        return self.drafted and float(self.score) == 0 and float(self.golden) > 0

    @property
    def review(self) -> bool:
        """A person must check it: Needs confirmation, a Medium zero, or a draft level with no score."""
        if self.level == dm.NEEDS:
            return True
        return self.level == dm.MEDIUM and self.drafted and float(self.score) == 0

    @property
    def handled(self) -> bool:
        return self.drafted or self.level == dm.NEEDS


def level_of(word: str) -> str:
    """The level for a Confidence cell: "Low" (earlier runs) is Needs confirmation; anything unknown is ""."""
    return dm.model_level(word) if word else ""


def _pct(n: int, d: int) -> str:
    return f"{n} of {d} ({100 * n / d:.0f}%)" if d else "-"


def metrics(items: list[Item]) -> dict:
    drafted = [i for i in items if i.drafted]
    agree = [i for i in drafted if i.agrees]
    review = [i for i in items if i.review or (i.level in dm.LEVELS and not i.drafted)]
    handled = [i for i in items if i.handled]
    right = [i for i in handled if i.level == dm.NEEDS or i.agrees]
    diffs = [float(i.score) - float(i.golden) for i in drafted]
    return {
        "mean_abs": round(sum(abs(d) for d in diffs) / len(diffs), 3) if diffs else None,
        "mean_signed": round(sum(diffs) / len(diffs), 3) if diffs else None,
        "rows": len(items),
        "drafted": len(drafted),
        "coverage": _pct(len(drafted), len(items)),
        "agree": len(agree),
        "agreement": _pct(len(agree), len(drafted)),
        "false_zeros": sum(i.false_zero for i in drafted),
        "review": len(review),
        "review_share": _pct(len(review), len(items)),
        "after_review": _pct(len(right), len(handled)),
        "after_review_n": len(handled),
    }


def groups(items: list[Item]) -> list[tuple[str, str, list[Item]]]:
    """(level, name, items): overall, then by confidence level, city, section and step."""
    out = [("Overall", "all", items)]
    for name in (*dm.LEVELS, "no confidence (strict row)"):
        sub = [
            i
            for i in items
            if (i.level == name or (name.startswith("no confidence") and i.level not in dm.LEVELS))
        ]
        if sub:
            out.append(("Confidence", name, sub))
    for key, title in (("city", "City"), ("section", "Section"), ("step", "Step")):
        for g in sorted({getattr(i, key) for i in items}):
            out.append((title, g, [i for i in items if getattr(i, key) == g]))
    return out


def table(items: list[Item]) -> list[dict]:
    return [{"level": lv, "group": g, **metrics(sub)} for lv, g, sub in groups(items)]


# -- the free simulation ---------------------------------------------------------------------------------------
def simulate(f: dict) -> tuple[float | None, str, str]:
    """(draft score, level, reason) for one row of an existing run, from its facts. No model call.

    Keys: code, ai (the AI's own score or None), status, zero_kind, zero_state, crawl, own_hits, archived (bool),
    benchmark (bool). The AI's own score is Step 3's, else Step 2's proposal. A row with doubtful evidence and no
    AI score gets no draft score here (a model call would be needed): it is Needs confirmation without a score."""
    ai, status, kind, state = (
        f.get("ai"),
        f.get("status", ""),
        f.get("zero_kind", ""),
        f.get("zero_state", ""),
    )
    if f.get("benchmark"):
        return ai, (LEFT if ai is None else ""), BENCHMARK
    if kind == "none":
        return ai, (LEFT if ai is None else ""), NO_ZERO
    hits = int(f.get("own_hits") or 0) + (1 if state == "blocked_by_scan" else 0)
    facts = dm.Facts(
        score=ai,
        answered=status.startswith("Answered"),
        quote_found=status.startswith("Answered"),
        zero_kind=kind,
        zero_state=state,
        crawl=f.get("crawl", ""),
        own_hits=int(f.get("own_hits") or 0),
        archived=bool(f.get("archived")),
    )
    if ai is not None:
        level, why = dm.confidence(facts)
        return ai, level, why
    if status == "Partially Answered" or hits or kind == "condition":
        return None, dm.NEEDS, "doubtful evidence, no draft score (a model call is needed)"
    if kind in ("absence", "mixed"):
        facts.score = 0.0
        level, why = dm.confidence(facts)
        return 0.0, level, why
    return None, dm.NEEDS, "no rule"
