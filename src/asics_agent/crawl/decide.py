"""The link decision hook: which link of a site to open next. Version 1 = rules only (no model, no network).

One interface, `LinkDecider.decide(link, question_context, site_context) -> Decision`. The crawler asks it where it
ranks a link (Crawler._rel / _enqueue). The hook only RANKS: it never skips a site and never drops a link.
When nothing scores above the threshold the fallback order is: sitemap seeds, the site's own search
(crawl/corroborate.py), shallow breadth-first, then the flag "no matching link found".

The rules are data (data/priority_pages.yaml: `targets`, `never_fetch`, `decider`), taken from the ASICS 2027
Efficient Search Framework. This module knows no agency and no city, and reads no link the team cited and no
evaluation file.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import yaml

from asics_agent import source_requirements
from asics_agent.config import PROJECT_ROOT
from asics_agent.crawl import pages
from asics_agent.crawl.pages import PageLink, _has, _norm, slug_of

RULES_PATH = PROJECT_ROOT / "data" / "priority_pages.yaml"
FALLBACK_STEPS = (
    "sitemap seeds",
    "site search (corroborate.py)",
    "shallow breadth-first",
    "no matching link found",
)
TEXT_SCORE, URL_SCORE = 3.0, 2.0  # a link-text match and an address-only match (same scale as Crawler._rel)
DEMAND_BONUS = 1.0  # at most, for how many questions the target serves
DEMAND_FULL = 10  # this many questions asking for a target = the full bonus
REPEAT_STEP = 0.2  # taken off per link already taken for the same target
NEVER_FETCH_SCORE = -1.0


class LinkDeciderError(ValueError):
    """An unknown or not-yet-built link decider was asked for."""


@dataclass(frozen=True)
class Decision:
    score: float  # same scale as Crawler._rel: 3+ = a link a question needs, below 0 = never fetch
    confidence: float  # 0 to 1
    reason: str
    source: str  # "rules" or "model"
    target: str = ""  # the target code the score comes from ("" = none)


@dataclass(frozen=True)
class QuestionContext:
    """What the questions ask for: how many need each requirement tag, and all the evidence text."""

    tag_counts: dict = field(default_factory=dict)
    evidence: str = ""

    @classmethod
    def from_requirements(cls, table=None) -> "QuestionContext":
        """The whole bank (the site is crawled once, for every question). Read only."""
        table = table or source_requirements.load()
        counts: dict[str, int] = {}
        texts = []
        for req in table.requirements.values():
            for tag in {t.strip() for g in req.groups for t in g if t.strip()}:
                counts[tag] = counts.get(tag, 0) + 1
            texts.append(f"{req.check} {req.evidence}".lower())
        return cls(counts, "\n".join(texts))


@dataclass
class SiteContext:
    """What the crawl has already taken from this site: links per target (so one target does not crowd out
    the others) and the targets still without a link."""

    taken: dict = field(default_factory=dict)

    def note(self, decision: Decision) -> None:
        if decision.target and decision.score > 0:
            self.taken[decision.target] = self.taken.get(decision.target, 0) + 1


class LinkDecider(Protocol):
    threshold: float

    def decide(
        self, link: PageLink, question_context: QuestionContext, site_context: SiteContext
    ) -> Decision: ...


@dataclass(frozen=True)
class Target:
    code: str
    label: str
    family: str
    serves: tuple
    tags: tuple
    evidence_words: tuple
    words: tuple
    url_words: tuple
    types: tuple


class RulesDecider:
    source = "rules"

    def __init__(self, targets: tuple[Target, ...], never: tuple[str, ...], threshold: float = 3.0):
        self.targets, self.never, self.threshold = targets, never, threshold

    @property
    def empty(self) -> bool:
        return not self.targets

    def demand(self, target: Target, qctx: QuestionContext) -> int:
        """How many questions ask for this target: by requirement tag, plus by words in the evidence text."""
        n = sum(qctx.tag_counts.get(t, 0) for t in target.tags)
        if not n and qctx.evidence and any(w.lower() in qctx.evidence for w in target.evidence_words):
            n = 1
        return n

    def decide(
        self, link: PageLink, question_context: QuestionContext, site_context: SiteContext
    ) -> Decision:
        text, slug = _norm(link.text), _norm(slug_of(link.url))
        if any(_has(w, text) or _has(w, slug) for w in self.never):
            return Decision(NEVER_FETCH_SCORE, 0.9, "never-fetch list (news, gallery, careers, archive ...)", "rules")
        best: Decision | None = None
        for t in self.targets:
            via = ""
            if any(_has(w, text) for w in t.words):
                via = "text"
            elif link.typed.via == "native" and set(link.typed.types) & set(t.types):
                via = "native"
            elif any(_has(w, slug) for w in t.url_words):
                via = "url"
            if not via:
                continue
            base = URL_SCORE if via == "url" else TEXT_SCORE
            demand = min(self.demand(t, question_context), DEMAND_FULL) / DEMAND_FULL
            repeats = site_context.taken.get(t.code, 0)
            score = max(base + DEMAND_BONUS * demand - REPEAT_STEP * repeats, 0.1)
            conf = 0.5 if via == "url" else 0.9
            if pages.non_latin(link.text):
                conf *= 0.7
            conf = round(conf, 2)
            reason = f"{t.label} (family {t.family}): {via} match"
            if best is None or (score, conf) > (best.score, best.confidence):
                best = Decision(round(score, 2), conf, reason, "rules", t.code)
        return best or Decision(0.0, 0.2, "no target word in the link text or address", "rules")


def load_decider(rules_path: Path | str | None = None) -> RulesDecider:
    data = yaml.safe_load(Path(rules_path or RULES_PATH).read_text(encoding="utf-8")) or {}
    low = lambda xs: tuple(str(x).lower() for x in xs or [])  # noqa: E731
    targets = tuple(
        Target(
            code=code,
            label=str(spec.get("label") or code),
            family=str(spec.get("family") or ""),
            serves=tuple(str(x) for x in spec.get("serves") or []),
            tags=tuple(str(x) for x in spec.get("tags") or []),
            evidence_words=low(spec.get("evidence_words")),
            words=low(spec.get("words")),
            url_words=low(spec.get("url_words")),
            types=tuple(str(x) for x in spec.get("types") or []),
        )
        for code, spec in (data.get("targets") or {}).items()
    )
    never = low((data.get("never_fetch") or {}).get("words"))
    threshold = float((data.get("decider") or {}).get("threshold", 3.0))
    return RulesDecider(targets, never, threshold)


def make_decider(name: str, rules_path: Path | str | None = None) -> RulesDecider:
    """The decider named by the `link_decider` setting. Only "rules" exists in version 1."""
    if name == "rules":
        return load_decider(rules_path)
    if name == "model":
        raise LinkDeciderError(
            "link_decider 'model' is not built yet (version 1 has rules only). Set link_decider: rules."
        )
    raise LinkDeciderError(f"Unknown link_decider {name!r}. The only choice now is 'rules'.")


def rank(
    links: list[PageLink], decider: LinkDecider, qctx: QuestionContext, sctx: SiteContext | None = None
) -> list[tuple[PageLink, Decision]]:
    """Pick links one by one, best first, the way the crawler takes them (each pick counts against its
    target, so one target does not fill the list). Nothing is dropped; never-fetch links come last."""
    sctx = sctx or SiteContext()
    left = list(links)
    out: list[tuple[PageLink, Decision]] = []
    while left:
        scored = [(decider.decide(lk, qctx, sctx), lk) for lk in left]
        best = max(scored, key=lambda x: (x[0].score, x[0].confidence, -left.index(x[1])))
        d, lk = best
        left.remove(lk)
        sctx.note(d)
        out.append((lk, d))
    return out


def fallback_steps(ranked: list[tuple[PageLink, Decision]], threshold: float) -> list[str]:
    """[] when some link scores at or above the threshold; else the fallback order (never "skip the site")."""
    if any(d.score >= threshold for _, d in ranked):
        return []
    return list(FALLBACK_STEPS)
