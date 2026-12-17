"""Is the crawl complete? The flag the zero gate reads.

COMPLETE only when all of these hold:
  1. the home page was read from the live site (not an archive);
  2. every topic page and document is resolved: read, or listed as inaccessible (which keeps the crawl
     INCOMPLETE). Topic pages are those whose type is marked `topic: true` in data/priority_pages.yaml
     (RTI s.4, finance and budget, services, grievance, board and officers, rules and Acts);
  3. the crawl reached saturation: the queue is empty, or the last `saturation` pages fetched, all less
     relevant than a topic link, added no topic page. The unvisited low-relevance remainder is recorded with
     its count and does not block;
  4. no safety cap (pages, time, attempts, host requests) stopped it.
  5. no priority page type is missing. If one is, the crawl is COMPLETE WITH GAPS: it does not open the zero
     gate for a question that needs that page type until a corroboration check passes (crawl/corroborate.py:
     sitemap.xml and robots.txt Sitemap lines, the site's own search, one site-restricted web search).
A page that failed, was only archived, was refused by robots.txt, is an Excel/Word file, or is a scan that
is not fully read blocks the crawl when it is a topic page. A scan that is not a topic page is recorded as
"not read: low relevance". In strict mode a menu link that failed blocks too, whatever its topic; in
lenient mode a dead menu link without a topic word is set aside.

The note it writes starts "SITE-CRAWL: complete" or "SITE-CRAWL: incomplete", the text the gate
(source_requirements.crawl_status) already reads. Plain code, no network, no model.
"""

from collections import Counter
from dataclasses import asdict, dataclass, field

from asics_agent.crawl import state
from asics_agent.crawl.state import CrawlState, Page

COMPLETE = "COMPLETE"
COMPLETE_WITH_GAPS = (
    "COMPLETE WITH GAPS"  # complete, but a priority page type was not found on the site
)
INCOMPLETE = "INCOMPLETE"
LISTED = 25  # how many addresses a note names; the full list is in the state file and Site Pages


@dataclass
class Coverage:
    status: str = INCOMPLETE
    reasons: list[str] = field(default_factory=list)  # why INCOMPLETE (empty when COMPLETE)
    stop_reason: str = ""
    readable: int = 0  # pages and documents read
    seconds: float = 0.0
    attempts: int = 0
    # topic pages
    topic_pages: int = 0
    topic_unresolved: list[str] = field(default_factory=list)  # "url (why)", these block
    # counted apart
    scans_blocking: int = 0
    scans_not_read_low_relevance: int = 0
    big_files: int = 0
    gated: list[str] = field(
        default_factory=list
    )  # "url (gated (captcha))": a person must open them
    needs_human_read: list[str] = field(
        default_factory=list
    )  # old Excel/Word, archives: "not read: needs human read"
    time_breakdown: dict = field(default_factory=dict)  # worker-seconds by what they were spent on
    failed: list[str] = field(
        default_factory=list
    )  # every failed page, "url (reason)", blocking or not
    skipped: list[str] = field(default_factory=list)  # every skipped page, "url (reason)"
    unvisited: int = 0  # still queued: the low-relevance remainder
    # priority page types: {code: pages read}; missing = none read
    priority_found: dict[str, int] = field(default_factory=dict)
    priority_missing: list[str] = field(default_factory=list)
    # non-English menus
    non_english_links: int = 0
    non_english_by: dict[str, int] = field(default_factory=dict)  # how each was recognised
    non_english_unclassified: int = 0
    crawl_delay: dict[str, float] = field(default_factory=dict)
    hosts: list[str] = field(default_factory=list)
    # the corroboration check of each missing priority type: {code: {"sitemap": [...], "site_search": ...,
    # "web_search": ..., "passed": bool}}
    corroboration: dict[str, dict] = field(default_factory=dict)
    seeded: dict[str, int] = field(default_factory=dict)  # {"offered": n, "queued": n}
    routes_found: int = 0  # single-page-app (#/) routes found after rendering
    # promotion to the Citation Sheet (crawl/promote.py); None = promotion has not run
    promoted: dict | None = None  # {"menu": rows from the menu crawl, "deep": rows promoted, "eligible": n, "cut": n}
    # pagination (crawl/pages.py find_pagers): {"lists": pages showing a pager, "followed": pager pages read,
    # "open": lists with something seen and not fully followed, "blocking": of those, on a topic page,
    # "client_side": tables paged on screen (all rows already in the page)}
    pagers: dict[str, int] = field(default_factory=dict)
    pager_open: list[str] = field(default_factory=list)  # "url (why)": blocks when on a topic page
    pager_listed: list[str] = field(default_factory=list)  # open, but not on a topic page: listed, no block
    cut_topic: list[str] = field(default_factory=list)  # topic-type pages read but not made a row (a cap cut them)

    @property
    def complete(self) -> bool:
        return self.status == COMPLETE

    @property
    def finished(self) -> bool:
        """Complete, or complete with gaps: nothing stopped the crawl and every topic page is resolved."""
        return self.status in (COMPLETE, COMPLETE_WITH_GAPS)

    @property
    def with_gaps(self) -> bool:
        return self.status == COMPLETE_WITH_GAPS

    @property
    def corroborated(self) -> list[str]:
        return [c for c, v in self.corroboration.items() if v.get("passed")]

    @property
    def uncorroborated(self) -> list[str]:
        return [c for c in self.priority_missing if c not in self.corroborated]

    def apply_promotion(self, menu_rows: int, deep_rows: int, eligible: int, cut: list[str], cut_topic: list[str]) -> None:
        """Record what became a Citation Sheet row. A crawl is not complete while a topic page it read is not
        a row: the zero gate trusts "complete" to mean the sheet holds what the site has."""
        self.promoted = {"menu": menu_rows, "deep": deep_rows, "eligible": eligible, "cut": len(cut)}
        self.cut_topic = list(cut_topic)
        if cut_topic:
            self.reasons.insert(0,
                f"{len(cut_topic)} topic page(s) were read but not added to the Citation Sheet (cut by the "
                f"promotion caps), for example {', '.join(cut_topic[:2])}"
            )
            self.status = INCOMPLETE

    def _promo(self) -> str:
        if not self.promoted:
            return ""
        p = self.promoted
        return (
            f", {p['menu'] + p['deep']} added to the Citation Sheet (menu {p['menu']} + site {p['deep']}; "
            f"{p['cut']} eligible pages cut by a cap)"
        )

    def _pager_text(self) -> str:
        p = self.pagers or {}
        if not p.get("followed") and not p.get("open"):
            return ""
        return f", pagination: {p.get('followed', 0)} extra list page(s) read, {p.get('open', 0)} list(s) not fully followed"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Coverage":
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def note(self, saturation: int = 30) -> str:
        """The text for the home page row's Notes (read back by source_requirements.crawl_status)."""
        found = ", ".join(f"{k} {v}" for k, v in self.priority_found.items() if v) or "none"
        missing = (
            f"; not found: {', '.join(self.priority_missing)}" if self.priority_missing else ""
        )
        if self.with_gaps:
            return (
                f"SITE-CRAWL: complete with gaps, {self.readable} pages read in {self.seconds / 60:.1f} min "
                f"({self.stop_reason}){self._promo()}, every topic page resolved; not found: {', '.join(self.priority_missing)}; "
                f"corroborated: {', '.join(self.corroborated) or 'none'}. "
                f"Priority pages found: {found}. A question that needs a page type that is not corroborated "
                f"stays held."
            )
        if self.complete:
            return (
                f"SITE-CRAWL: complete, {self.readable} pages read in {self.seconds / 60:.1f} min "
                f"({self.stop_reason}){self._promo()}{self._pager_text()}, every topic page resolved, {self.unvisited} low-relevance pages "
                f"not visited, {len(self.failed)} failed or skipped (listed in Site Pages). "
                f"Priority pages found: {found}{missing}."
            )
        why = "; ".join(self.reasons[:4]) or "not finished"
        if self.gated:
            why += f"; {len(self.gated)} page(s) gated (captcha or login), a person must open them"
        return (
            f"SITE-CRAWL: incomplete, {self.readable} pages read in {self.seconds / 60:.1f} min{self._promo()}{self._pager_text()}: {why}. "
            f"Priority pages found: {found}{missing}."
        )


def _blocks(page: Page, topic_codes: set[str], lenient: bool) -> str:
    """ "" when the page does not block a complete crawl, else why it does."""
    types = set(page.types) | {t for t in page.link_types.split(",") if t}
    topic = bool(types & topic_codes)
    on_topic = topic or bool(set(page.parent_types.split(",")) & topic_codes)
    s = page.status
    if s == state.DONE:
        return ""
    if s == state.THIN:
        return ""  # opened; its text was too short to keep, its links were followed
    if s == state.SCAN:
        return "a scan that is not read yet" if topic else ""
    if s == state.UNSUPPORTED:
        # an old Excel or Word file, an archive: only a high-priority topic page or document blocks
        return f"{page.detail}" if on_topic else ""
    if s == state.GATED:
        return page.detail if topic or page.depth == 0 or on_topic else ""
    if s == state.ARCHIVED:
        return "only an archived copy" if topic or page.depth == 0 else ""
    if s == state.SKIPPED:
        return (page.detail or "skipped") if topic or page.depth == 0 else ""
    if s == state.FAILED:
        if topic:
            return f"did not open ({page.fail})"
        if page.in_menu and not lenient:
            return f"a menu link that did not open ({page.fail}); strict mode"
        return ""
    if s == state.QUEUED:
        return "not fetched yet" if topic else ""
    return ""


def pager_why(p: Page) -> str:
    """Why a page's pagination is open: what was seen and not followed."""
    kinds = {k for k in p.pager.split(",") if k}
    bits = []
    if p.pager_cut:
        bits.append(f"{p.pager_cut} more page link(s) beyond the pager cap")
    if "load-more" in kinds:
        bits.append("a Load More that was seen but not clicked")
    if "view-all-js" in kinds:
        bits.append("a View all button with no address")
    if not bits:
        bits.append("a pager with no link to follow")
    return ", ".join(bits)


def pagination_cell(p: Page, children: dict[str, int]) -> str:
    """The Site Pages "Pagination" cell of one page."""
    kinds = [k for k in p.pager.split(",") if k]
    if p.pager_root and not kinds:
        return "page of a list (reached by its pager)"
    if not kinds:
        return ""
    followed = children.get(p.pager_root or p.key, 0)
    head = ", ".join(kinds)
    if kinds == ["client-side"]:
        return "table paged on screen: all rows are in the page, nothing to follow"
    if p.pager_open:
        return f"{head}: OPEN, {pager_why(p)}; {followed} list page(s) followed"
    tail = f"followed to its end ({followed} list page(s) read)" if followed else "nothing more to follow"
    return f"{head}: {tail}"


def evaluate(
    db: CrawlState,
    rules,
    cfg,
    stop_reason: str,
    gate,
    hosts,
    fetched: int,
    attempts: int,
    seconds: float,
) -> Coverage:
    topic_codes = set(rules.topic_codes)
    allp = db.pages()
    cov = Coverage(stop_reason=stop_reason, seconds=seconds, attempts=attempts, hosts=sorted(hosts))
    cov.readable = sum(p.status == state.DONE for p in allp)
    cov.crawl_delay = {h: round(d, 1) for h, d in getattr(gate, "crawl_delay", {}).items()}
    reasons: list[str] = []

    home = next((p for p in allp if p.depth == 0), None)
    if home is None or home.status != state.DONE:
        why = (
            "not opened"
            if home is None
            else {
                state.ARCHIVED: "only an archived copy exists",
                state.FAILED: f"did not open ({home.fail})",
                state.THIN: "too little text to keep",
            }.get(home.status, home.status)
        )
        reasons.append(f"the home page was not read from the live site ({why})")

    counts = Counter()
    for p in allp:
        types = set(p.types) | {t for t in p.link_types.split(",") if t}
        topic = bool(types & topic_codes)
        if topic:
            cov.topic_pages += 1
        if p.status == state.FAILED:
            cov.failed.append(f"{p.url} ({p.fail or 'failed'})")
            if p.kind == "big" or p.fail == "too_large":
                cov.big_files += 1
        elif p.status == state.GATED:
            cov.gated.append(f"{p.url} ({p.detail})")
        elif p.status == state.UNSUPPORTED:
            cov.needs_human_read.append(f"{p.url} ({p.detail})")
        elif p.status in (state.SKIPPED, state.ARCHIVED):
            cov.skipped.append(f"{p.url} ({p.detail or p.status})")
        elif p.status == state.SCAN:
            if topic:
                cov.scans_blocking += 1
            else:
                cov.scans_not_read_low_relevance += 1
                cov.skipped.append(f"{p.url} (not read: low relevance)")
        elif p.status == state.QUEUED:
            if not topic:
                cov.unvisited += 1
        if why := _blocks(p, topic_codes, cfg.lenient):
            cov.topic_unresolved.append(f"{p.url} ({why})")
            counts[why.split(" (")[0]] += 1
        if p.non_english:
            cov.non_english_links += 1
            if p.types or p.link_types:
                cov.non_english_by[p.via or "slug"] = cov.non_english_by.get(p.via or "slug", 0) + 1
            else:
                cov.non_english_unclassified += 1

    lists = followed = client = 0
    for p in allp:
        if p.pager_root and p.status == state.DONE:
            followed += 1
        if p.status != state.DONE or not p.pager:
            continue
        kinds = {k for k in p.pager.split(",") if k}
        if kinds == {"client-side"}:
            client += 1
            continue
        lists += 1
        if not p.pager_open:
            continue
        types = set(p.types) | {t for t in p.link_types.split(",") if t}
        on_topic = bool(types & topic_codes) or bool(set(p.parent_types.split(",")) & topic_codes)
        (cov.pager_open if on_topic else cov.pager_listed).append(f"{p.url} ({pager_why(p)})")
    cov.pagers = {
        "lists": lists,
        "followed": followed,
        "open": len(cov.pager_open) + len(cov.pager_listed),
        "blocking": len(cov.pager_open),
        "client_side": client,
    }

    for t in rules.types:
        if t.priority:
            n = sum(p.status == state.DONE and t.code in p.types for p in allp)
            cov.priority_found[t.code] = n
            if n == 0:
                cov.priority_missing.append(t.code)

    if cov.topic_unresolved:
        reasons.append(
            f"{len(cov.topic_unresolved)} topic page(s) not resolved ("
            + ", ".join(f"{n} {w}" for w, n in counts.most_common(4))
            + "): "
            + ", ".join(cov.topic_unresolved[:3])
        )
    if cov.pager_open:
        reasons.append(
            f"{len(cov.pager_open)} list page(s) on a topic show pagination or a Load More that was not fully "
            f"followed, so documents may be missing: {', '.join(cov.pager_open[:2])}"
        )
    if stop_reason not in ("queue exhausted", "saturated"):
        reasons.append(stop_reason)
    if cov.readable == 0:
        reasons.append("no page was read")
    elif cov.topic_pages == 0 or not any(cov.priority_found.values()):
        # a crawl that found no topic page at all cannot show that something is missing from a site: its
        # menu may not have been read (drawn by script, or links that are not anchors), or the start page
        # is not the agency's real site
        reasons.append(
            "no topic page was found among the pages read: the start page may not be the agency's "
            "own site, or its menu could not be read"
        )
    cov.reasons = reasons
    cov.status = INCOMPLETE if reasons else COMPLETE_WITH_GAPS if cov.priority_missing else COMPLETE
    cov.seeded = db.get("seeded", {}) or {}
    cov.routes_found = db.count("url LIKE '%#/%'")
    return cov
