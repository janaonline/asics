"""Promotion: which pages the deep crawler read become Citation Sheet rows. Rules only: no model, no network.

The menu crawl (links/crawl.py) opens the first 15 menu links. The site crawl (crawl/crawler.py) reads many more
pages and documents. This module picks, from the pages the crawl read, the few that are worth a row, and records for
EVERY page it looked at what happened, in the crawl state (`promotion`, `promoted_rank`), so the Site Pages sheet shows
why a page is or is not a row and a person can tune the caps from the first run.

A page is ELIGIBLE when it was read from the live site (no archived copy, no scan, no old Office format), sits on the
agency's confirmed site, is not the home page, is not a never-fetch link (news, gallery, careers ... decide.py), and:
  * its link decision score without the repeat penalty (`decision_raw`) is at or above the hook's threshold, or
  * its page type is a topic type (data/priority_pages.yaml `topic: true`) even when the score is lower.
It is DROPPED as a duplicate when its address is already a row (menu rows, finder rows, earlier rows, team rows and
human-verified rows alike); such a row is never replaced. The rest are ranked (score first, topic-type pages after,
then shallow first, then first seen), and taken best first under two caps: per target (so 15 RTI pages cannot push out
Finance; rows already in the sheet for a target count against it) and per agency.
"""

import re
from dataclasses import dataclass, field

from asics_agent.crawl import state
from asics_agent.crawl.state import CrawlState, Page
from asics_agent.links import marks
from asics_agent.links.fetch_chain import norm_key

READABLE_FORMATS = {"HTML", "PDF", "Excel", "Word"}
ORIGIN = re.compile(r"crawl: (?:menu|site), (?:depth \d+, )?rank \d+, target ([\w:-]+)\.")
NO_TARGET = "none"


@dataclass
class Promoted:
    page: Page
    rank: int  # rank among every eligible page (gaps show where a cap cut)
    target: str
    raw: float
    by: str  # "score" or "topic type"

    @property
    def label(self) -> str:
        return f"crawl: site, depth {self.page.depth}, rank {self.rank}, target {self.target}."


@dataclass
class PromotionResult:
    promoted: list[Promoted] = field(default_factory=list)
    cut: list[Promoted] = field(default_factory=list)  # eligible, cut by a cap
    duplicates: int = 0
    eligible: int = 0

    @property
    def cut_topic(self) -> list[Promoted]:
        """Cut pages that a crawl's completeness depends on: those of a topic type."""
        return [c for c in self.cut if c.by == "topic type" or c.page.topic]


def existing_targets(rows) -> dict[str, int]:
    """How many rows already hold each target, read from the origin label of the menu and site rows."""
    counts: dict[str, int] = {}
    for s in rows:
        for m in ORIGIN.finditer(getattr(s, "notes", "") or ""):
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return counts


def _not_eligible(p: Page, own_ok, topic_codes: set[str], threshold: float) -> str:
    """"" when the page may be promoted, else the reason it may not (kept short; shown in Site Pages)."""
    if p.status != state.DONE:
        return ""  # not read: Site Pages shows its own status; no promotion line
    if p.depth == 0:
        return "the home page"
    if not own_ok(p.url):
        return "not promoted: not on the confirmed website"
    if p.decision_score < 0:
        return "not promoted: never-fetch link (news, gallery, careers, archive ...)"
    if marks.cannot_support_zero(p.copy_type) or marks.is_archived(p.copy_type):
        return "not promoted: not a live copy (archived or partly read)"
    if p.fmt not in READABLE_FORMATS:
        return f"not promoted: {p.fmt or 'unknown format'} is not read by the app (needs human read)"
    types = set(p.types) | {t for t in p.link_types.split(",") if t}
    if p.decision_raw < threshold and not (types & topic_codes):
        return f"not promoted: score {p.decision_raw:g} is below {threshold:g} and the page is not a topic type"
    return ""


def promote(
    db: CrawlState,
    existing_rows,
    *,
    own_ok,
    threshold: float,
    topic_codes: set[str],
    per_target: int,
    per_agency: int,
) -> PromotionResult:
    """Choose the pages to promote and record the outcome of every read page in the state file.

    `existing_rows`: every row the agency already has (Source objects). `own_ok(url)`: is the address on the
    agency's confirmed site. Idempotent: the outcome of a page is rewritten on every call."""
    result = PromotionResult()
    have = {norm_key(s.url) for s in existing_rows if getattr(s, "url", "")}
    taken = existing_targets(existing_rows)
    eligible: list[Promoted] = []
    outcomes: dict[str, tuple[str, int]] = {}
    for p in db.pages():
        why = _not_eligible(p, own_ok, topic_codes, threshold)
        if p.status == state.DONE and why:
            outcomes[p.key] = (why if why != "the home page" else "", 0)
            continue
        if p.status != state.DONE:
            outcomes[p.key] = ("", 0)
            continue
        if p.key in have or (p.final_url and norm_key(p.final_url) in have):
            result.duplicates += 1
            outcomes[p.key] = ("not promoted: already a Citation Sheet row (kept as it is)", 0)
            continue
        types = [t for t in p.types if t in topic_codes] or [
            t for t in p.link_types.split(",") if t in topic_codes
        ]
        by = "score" if p.decision_raw >= threshold else "topic type"
        target = p.decision_target or (f"type:{types[0]}" if types else NO_TARGET)
        eligible.append(Promoted(p, 0, target, round(p.decision_raw, 2), by))
    eligible.sort(
        key=lambda e: (e.by != "score", -e.raw, e.page.depth, e.page.seq, e.page.url)
    )
    for i, e in enumerate(eligible, start=1):
        e.rank = i
    for e in eligible:
        full_target = taken.get(e.target, 0) >= per_target
        full_agency = len(result.promoted) >= per_agency
        if full_agency or full_target:
            result.cut.append(e)
            cap = f"per agency {per_agency}" if full_agency else f"per target {per_target}"
            outcomes[e.page.key] = (
                f"cut by cap ({cap}): target {e.target}, raw score {e.raw:g}, rank {e.rank}",
                0,
            )
            continue
        taken[e.target] = taken.get(e.target, 0) + 1
        result.promoted.append(e)
        outcomes[e.page.key] = (f"promoted: {e.label}", e.rank)
    result.eligible = len(eligible)
    for key, (text, rank) in outcomes.items():
        db.update(key, promotion=text, promoted_rank=rank)
    return result
