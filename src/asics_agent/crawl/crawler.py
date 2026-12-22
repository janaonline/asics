"""The site crawler: a priority pass, then breadth-first crawling of an agency's own website.

Pages are fetched only through `fetch` (the fetch chain in production), one URL at a time, so robots.txt,
the per-host limit of 2, the copy marks, the shared cache, the failure cache and the scan queue are the
chain's own. The crawler adds what the chain does not have: a queue and its order, the caps, politeness
(the Crawl-delay of robots.txt, a request cap per host, a back-off after 429 and 5xx), the completeness
test (coverage.py) and resuming (state.py).

Order of work. Every link is typed from its words and address (pages.py, data/priority_pages.yaml). The
home page goes first. The priority pass opens every menu link and every link typed as a priority page
(RTI s.4 disclosures, finance and budget, services, grievance, board and officers, rules and Acts) up to its
own page budget. Then everything else, most relevant first and shallowest first, down to the depth cap.
Only readable pages count against the page cap. A scan is not counted and is listed as "needs human read" (Step 1 gives the crawl no scan-reading budget, so nothing is queued for a model); a
failure is retried once after the rest of the queue. The crawl stops when the queue is empty, when the last
`saturation` pages fetched (all less relevant than a topic link) added no topic page, or when a safety cap
is hit. coverage.evaluate then says COMPLETE or INCOMPLETE and why.
"""

import dataclasses
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from asics_agent.crawl import coverage, decide, pages, state
from asics_agent.crawl.state import CrawlState, Page
from asics_agent.cutoff import all_dates
from asics_agent.links import marks
from asics_agent.links.accessibility import site_of
from asics_agent.links.fetch_chain import norm_key
from asics_agent.models import AccessCheck

Fetcher = Callable[[str], AccessCheck]
# What a HEAD request told about a document: (size in bytes or None, content type, "ok" | "robots" | "error")
HeadInfo = tuple[int | None, str, str]
Header = Callable[[str], HeadInfo | None]

BACKOFF_STATUS = {429, 500, 502, 503, 504}
DEAD_STATUS = {404, 410}
MAX_BACKOFF = 60.0
CIRCUIT_BREAKER = 8  # consecutive CONNECTION failures or timeouts (fail "network") on one host before the crawl stops asking it
SLOW_BREAKER = 5  # slow failures (SLOW_FAILURE seconds or more) in a row on one host ...
BREAKER_PAUSE = (
    600.0  # ... and the host is not asked for this many seconds: its pages are recorded as failed
)
RETRY_PHASE = 9  # failures wait at the end of the queue for one more try
SLOW_FAILURE = (
    30.0  # seconds: a page that failed after this long is not tried again (the chain already
)
# retried it, with its address variants, for that long; a second go costs as much and has not helped)


OFF = 10**9  # "no limit" for a count cap


@dataclass
class CrawlConfig:
    pages: int = 250
    minutes: float = 15.0
    attempts: int = 600
    depth: int = 3
    priority_pages: int = 40
    saturation: int = 30
    host_requests: int = 1200
    workers: int = 2
    lenient: bool = False  # crawl_incomplete_on_dead_link: lenient
    doc_extra_depth: int = 1  # a document one link below the depth cap is still taken
    doc_mb_topic: float = 60.0  # a document on a topic is not downloaded above this size (MB)
    doc_mb_other: float = (
        10.0  # ... and any other document above this one (not read: low relevance)
    )
    min_delay: float = (
        0.0  # seconds between requests to one host (robots.txt Crawl-delay can only raise it)
    )
    pager_per_list: int = 10  # pages followed along one list's pagination (rel=next, ?page=N, numbered links)
    pager_per_agency: int = 30  # ... and in all for one agency
    link_map: bool = False  # the link map (crawl/link_map.py): documents are listed, not downloaded; no model, no promotion
    # The decision crawl's two caps (0 = off: the old single `pages` cap applies). A PARENT page is an HTML page that was
    # read; a document (PDF, Excel, Word, CSV) is counted apart. When one is full the crawl goes on with the other kind
    # and stops, with its own reason, when both are full or the queue of the other kind is empty.
    parent_pages: int = 0
    doc_pages: int = 0

    @classmethod
    def for_decisions(cls, settings) -> "CrawlConfig":
        """The crawl used when the decision tool is on (`site_decisions`): the limits that stopped a crawl early are lifted
        and two caps count the cost instead: HTML pages and documents read. Robots, Crawl-delay, back-off, the host
        breakers and the download sizes (30 / 100 MB) stay."""
        g = lambda name, default: getattr(settings, name, default)  # noqa: E731
        parents, docs = int(g("site_crawl_parent_pages", 800)), int(g("site_crawl_doc_pages", 100))
        return cls(
            pages=parents + docs,
            parent_pages=parents,
            doc_pages=docs,
            minutes=float(g("site_decisions_crawl_minutes", 120.0)),
            attempts=OFF,
            depth=8,
            priority_pages=0,
            saturation=OFF,
            host_requests=20_000,
            doc_extra_depth=2,
            doc_mb_other=60.0,
            lenient=g("crawl_incomplete_on_dead_link", "strict") == "lenient",
            pager_per_list=50,
            pager_per_agency=500,
        )

    @classmethod
    def from_settings(cls, settings) -> "CrawlConfig":
        g = lambda name, default: getattr(settings, name, default)  # noqa: E731
        if g("site_decisions", False):
            return cls.for_decisions(settings)
        return cls(
            pages=int(g("site_crawl_pages", 250)),
            minutes=float(g("site_crawl_minutes", 15.0)),
            attempts=int(g("site_crawl_attempts", 600)),
            depth=int(g("site_crawl_depth", 3)),
            priority_pages=int(g("site_crawl_priority_pages", 40)),
            saturation=int(g("site_crawl_saturation", 30)),
            host_requests=int(g("site_crawl_host_requests", 1200)),
            lenient=g("crawl_incomplete_on_dead_link", "strict") == "lenient",
            pager_per_list=int(g("site_crawl_pager_per_list", 10)),
            pager_per_agency=int(g("site_crawl_pager_per_agency", 30)),
        )


@dataclass
class CrawlResult:
    coverage: coverage.Coverage
    stop_reason: str
    seconds: float
    attempts: int
    fetched: int  # pages read in this run (resumed pages are not counted again)


class HostGate:
    """Politeness per host: a minimum gap between requests (the larger of the configured gap, the site's
    Crawl-delay and the back-off after an error), and a request count for the host's cap."""

    def __init__(self, delay_for: Callable[[str], float], min_delay: float, sleep, clock):
        self._delay_for, self._min, self._sleep, self._clock = delay_for, min_delay, sleep, clock
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self.backoff: dict[str, float] = {}
        self.requests: Counter = Counter()
        self.failures: Counter = Counter()  # consecutive failures per host
        self.crawl_delay: dict[str, float] = {}
        self.slept = 0.0  # seconds spent waiting for the crawl delay or a back-off

    def wait(self, url: str) -> float:
        """Sleep until this host may be asked again; returns the seconds slept."""
        host = site_of(url)
        with self._lock:
            gap = max(self._min, self._delay_for(url), self.backoff.get(host, 0.0))
            if gap:
                self.crawl_delay[host] = gap
            now = self._clock()
            start = max(now, self._next.get(host, 0.0))
            self._next[host] = start + gap
        slept = max(0.0, start - now)
        if slept:
            self._sleep(slept)
            with self._lock:
                self.slept += slept
        return slept

    def count(self, host: str, n: int) -> None:
        with self._lock:
            self.requests[host] += n

    def slow_down(self, host: str) -> float:
        with self._lock:
            self.backoff[host] = min(MAX_BACKOFF, max(2.0, self.backoff.get(host, 0.0) * 2))
            return self.backoff[host]

    def recovered(self, host: str) -> None:
        with self._lock:
            self.failures[host] = 0
            if host in self.backoff:
                self.backoff[host] /= 2
                if self.backoff[host] < 1:
                    del self.backoff[host]


def _meta(html: str, *names: str) -> str:
    for n in names:
        m = re.search(
            rf'<meta[^>]+(?:name|property|itemprop)=["\']{re.escape(n)}["\'][^>]*content=["\']([^"\']+)',
            html,
            re.I,
        ) or re.search(
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:name|property|itemprop)=["\']{re.escape(n)}["\']',
            html,
            re.I,
        )
        if m:
            return m.group(1).strip()
    return ""


def _title(html: str, text: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    if m and (t := re.sub(r"\s+", " ", m.group(1)).strip()):
        return t[:200]
    for line in text.splitlines():
        if line.strip() and not line.startswith("SOURCE URL"):
            return line.strip()[:200]
    return ""


def _read_text(path: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""
    return text.split("\n\n", 1)[1] if text.startswith("SOURCE URL:") and "\n\n" in text else text


_UPLOADED = re.compile(
    r"(?:uploaded|updated|last updated|modified|posted)\s*(?:on|:)?\s*([^\n]{0,24})", re.I
)


def _dates(url: str, html: str, text: str) -> tuple[str, str]:
    """(publication date, upload date) as far as the page says: meta tags, "Published/Uploaded on" lines, an
    upload folder in the address (/uploads/2024/05/). Empty when the page does not say; never a guess."""
    pub = _meta(
        html, "article:published_time", "datePublished", "DC.date.issued", "DC.date", "date"
    )
    upl = _meta(html, "article:modified_time", "dateModified", "last-modified")
    head = text[:3000]
    if not pub and (m := re.search(r"published\s*(?:on|:)?\s*([^\n]{0,24})", head, re.I)):
        if d := all_dates(m.group(1)):
            pub = d[0].isoformat()
    if not upl and (m := _UPLOADED.search(head)):
        if d := all_dates(m.group(1)):
            upl = d[0].isoformat()
    if not upl and (
        m := re.search(r"/(?:wp-content/)?uploads?/((?:19|20)\d{2})/(\d{1,2})/", url, re.I)
    ):
        upl = f"{m.group(1)}-{int(m.group(2)):02d}"
    return pub[:10], upl[:10]


class Crawler:
    def __init__(
        self,
        state_db: CrawlState,
        home_url: str,
        hosts: set[str] | frozenset[str],
        fetch: Fetcher,
        config: CrawlConfig | None = None,
        *,
        head: Header | None = None,
        delay_for: Callable[[str], float] = lambda url: 0.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rules: pages.Rules | None = None,
        today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
        seeds: list | None = None,
        decider: "decide.LinkDecider | None" = None,
        progress: Callable[[dict], None] | None = None,
        progress_every: float = 60.0,
    ):
        self.db = state_db
        self.home = home_url
        self.hosts = frozenset(
            {site_of(home_url), *(site_of(h) if "/" in h else h for h in hosts)} - {""}
        )
        self.fetch, self.head = fetch, head
        self.cfg = config or CrawlConfig()
        self.rules = rules or pages.load_rules()
        self.clock, self.sleep, self.today = clock, sleep, today
        self.gate = HostGate(delay_for, self.cfg.min_delay, sleep, clock)
        self.attempts = 0
        self.fetched = 0
        self.priority_used = 0
        self.no_topic_run = 0
        self._stop = ""
        self.time: Counter = Counter()  # worker-seconds by what they were spent on
        self.seeds = list(seeds or [])
        self.progress, self.progress_every = progress, progress_every
        self._last_report = 0.0
        self.slow_run: Counter = Counter()  # consecutive slow failures per host
        self.breaker_until: dict[str, float] = {}  # host -> crawl clock time the pause ends
        self.breaker_hits: Counter = Counter()  # pages recorded as failed by the breaker, per host
        self._topic_codes = set(self.rules.topic_codes)
        # The link decision hook (crawl/decide.py). None or an empty rule table = off: the order below is the old one.
        self.decider = None if decider is None or getattr(decider, "empty", False) else decider
        self.qctx = decide.QuestionContext.from_requirements() if self.decider else None
        self.sctx = decide.SiteContext()
        self.decided = 0
        self.above = 0

    # -- queue --------------------------------------------------------------------------------------
    def _decide(self, link: pages.PageLink) -> "decide.Decision | None":
        if self.decider is None:
            return None
        d = self.decider.decide(link, self.qctx, self.sctx)
        self.sctx.note(d)
        self.decided += 1
        self.above += d.score >= self.decider.threshold
        return d

    def _decide_page(self, links: list[pages.PageLink], parent: Page) -> dict:
        """One ask per page: the decisions for every new link of `parent`, keyed by address. The link carries the
        depth it would have and its language, so a decider can use them."""
        if self.decider is None or not links:
            return {}
        depth = parent.depth + 1
        marked = [
            dataclasses.replace(lk, depth=depth, language=lk.language or pages.language_of(lk.text))
            for lk in links
        ]
        out = decide.decide_many(self.decider, marked, self.qctx, self.sctx)
        self.decided += len(out)
        self.above += sum(d.score >= self.decider.threshold for d in out)
        return {lk.url: d for lk, d in zip(links, out, strict=True)}

    def _rel(
        self, typed: pages.Typed, in_menu: bool, is_doc: bool, decision: "decide.Decision | None" = None
    ) -> float:
        topic = typed.topic
        rel = 3.0 if topic else (1.0 if typed.types else 0.0)
        if decision is not None:
            if decision.score < 0:  # never fetch: last in line, never dropped
                return 0.0
            if decision.score > 0:
                rel = decision.score
        if in_menu:
            rel += 0.5
        if is_doc and topic:
            rel += 0.25
        return rel

    def _is_topic(self, types) -> bool:
        return bool(set(types) & self._topic_codes)

    def _enqueue(
        self,
        link: pages.PageLink,
        parent: Page,
        parent_types: list[str],
        *,
        priority: bool,
        decision: "decide.Decision | None" = None,
    ) -> None:
        key = norm_key(link.url)
        if self.db.has(key):
            return
        fmt = pages.format_of(link.url)
        unread = pages.unread_format(link.url, self.rules)
        is_doc = fmt != "HTML"
        depth = parent.depth + 1
        limit = self.cfg.depth + (self.cfg.doc_extra_depth if is_doc else 0)
        if depth > limit:
            return
        typed = link.typed
        decision = decision if decision is not None else self._decide(link)
        raw = None
        if decision is not None:  # the score without the repeat penalty; a model's decision has none
            raw = decision if decision.source != "rules" else self.decider.decide(link, self.qctx, decide.SiteContext())
        never = decision is not None and decision.score < 0
        prio_types = {t.code for t in self.rules.types if t.priority}
        matched = decision is not None and decision.score >= self.decider.threshold
        in_priority = (
            priority
            and not never
            and (link.in_menu or bool(set(typed.types) & prio_types) or matched)
        )
        on_topic = typed.topic or self._is_topic(parent_types)
        # a document that is not on a topic is read last, after every page (so is a never-fetch link)
        phase = 0 if in_priority else (2 if (is_doc and not on_topic) or never else 1)
        page = Page(
            key=key,
            url=link.url,
            host=site_of(link.url),
            depth=depth,
            parent=parent.url,
            anchor=link.text,
            in_menu=int(link.in_menu),
            phase=phase,
            kind="doc" if is_doc else "page",
            link_types=",".join(typed.types),
            parent_types=",".join(parent_types),
            rel=self._rel(typed, link.in_menu, is_doc, decision),
            fmt=fmt,
            non_english=int(typed.non_english),
            via=typed.via,
            seq=self.db.next_seq(),
            decision_score=decision.score if decision is not None else 0.0,
            decision_raw=raw.score if raw is not None else 0.0,
            decision_target=(raw.target or decision.target) if decision is not None else "",
            decision_reason=raw.reason if raw is not None else "",
        )
        if unread:
            page.status = state.UNSUPPORTED
            page.detail = f"not read: needs human read ({unread})"
            page.machine_readable = "unknown"
            page.page_types = page.link_types
            page.topic = int(typed.topic)
        self.db.add(page)

    def _plant(self, home: Page) -> None:
        """Queue the seeds (sitemap, robots.txt, Citation Sheet URLs) as pages one step from the home page. A
        seed is typed from its address like a link; a Citation Sheet URL and a sitemap URL typed as a priority
        type go in the priority pass."""
        prio_types = {t.code for t in self.rules.types if t.priority}
        planted = 0
        for sd in self.seeds:
            if not pages.same_site(sd.url, self.hosts):
                continue
            typed = pages.classify("", sd.url)
            link = pages.PageLink(sd.url, "", False, 0, typed)
            before = self.db.count()
            self._enqueue(link, home, [], priority=bool(set(typed.types) & prio_types))
            if self.db.count() > before:
                page = self.db.page(norm_key(sd.url))
                if page is not None:
                    fields = {"seed": sd.how}
                    if sd.how in ("citation sheet", "menu") and page.phase != 0:
                        fields["phase"] = (
                            0  # a page already cited, or opened by the menu crawl, is read in the priority pass
                        )
                    self.db.update(page.key, **fields)
                    planted += 1
        if self.seeds:
            self.db.set("seeded", {"offered": len(self.seeds), "queued": planted})

    def _seed(self) -> Page:
        key = norm_key(self.home)
        if not self.db.has(key):
            self.db.add(
                Page(
                    key=key,
                    url=self.home,
                    host=site_of(self.home),
                    depth=0,
                    phase=0,
                    rel=100.0,
                    seq=1,
                    anchor="home",
                )
            )
        return self.db.page(key)

    # -- one page -----------------------------------------------------------------------------------
    def _limit_mb(self, page: Page) -> float:
        topic = self._is_topic([*page.link_types.split(","), *page.parent_types.split(",")])
        return self.cfg.doc_mb_topic if topic else self.cfg.doc_mb_other

    def _fetch_one(self, page: Page) -> tuple[AccessCheck, float, float]:
        """(the chain's result, seconds spent fetching, seconds spent waiting for the host)."""
        waited = 0.0
        t0 = self.clock()
        if page.kind == "doc" and self.head is not None and page.attempts == 0:
            # size and type are asked before a document is downloaded
            waited += self.gate.wait(page.url)
            info = self.head(page.url)
            self.gate.count(page.host, 1)
            if info is not None:
                size, ctype, status = info
                limit = self._limit_mb(page)
                if status == "robots":
                    check = AccessCheck(url=page.url, failure="robots")
                    check.verification_status = "Human Verification Required"
                    check.reasons.append("robots.txt does not allow automated access")
                    return check, self.clock() - t0 - waited, waited
                if size is not None and size > limit * 1024 * 1024:
                    check = AccessCheck(url=page.url, failure="too_large", content_type=ctype)
                    check.verification_status = "Human Verification Required"
                    check.reasons.append(
                        f"{size / 1024 / 1024:.0f} MB, over the {limit:g} MB limit: not downloaded"
                    )
                    check.stages = ["HEAD: size checked before downloading"]
                    return check, self.clock() - t0 - waited, waited
        waited += self.gate.wait(page.url)
        check = self.fetch(page.url)
        return check, max(0.0, self.clock() - t0 - waited), waited

    def _kind_of_time(self, page: Page, check: AccessCheck, ok: bool) -> str:
        if not ok:
            return "failures and retries"
        if marks.has(check.copy_type, marks.BROWSER):
            return "browser renders"
        if page.kind == "doc":
            return "PDFs and documents"
        return "plain pages"

    def _record(self, page: Page, check: AccessCheck, seconds: float = 0.0) -> None:
        """Turn one chain result into the page's state (and its links into queued pages)."""
        host = page.host
        self.gate.count(host, max(1, len(check.stages)))
        self.attempts += 1
        ok = check.verification_status == "Verified"
        self.time[self._kind_of_time(page, check, ok)] += seconds
        if ok:
            self.slow_run[host] = 0
        elif seconds >= SLOW_FAILURE:
            self.slow_run[host] += 1
            if self.slow_run[host] >= SLOW_BREAKER:  # the host is not asked again for a while
                self.breaker_until[host] = self.clock() + BREAKER_PAUSE
                self.slow_run[host] = 0
        else:
            self.slow_run[host] = 0
        updates: dict = {
            "attempts": page.attempts + 1,
            "copy_type": check.copy_type,
            "final_url": check.final_url or "",
            "retrieved": self.today(),
            "seconds": round(page.seconds + seconds, 2),
            "stages": " | ".join(check.stages)[:500],
            "seq": self.db.next_seq() if page.seq == 0 else page.seq,
        }
        copy = check.copy_type or ""
        if ok and marks.is_archived(copy):
            self.gate.recovered(host)
            self.db.update(
                page.key,
                status=state.ARCHIVED,
                detail=f"only an archived copy exists ({copy})",
                **updates,
            )
            return
        if ok and (
            marks.has(copy, marks.PARTIAL_SCAN)
            or marks.has(copy, marks.CHECK_TRANSCRIPTION)
            or marks.has(copy, marks.SCAN_PENDING)
        ):
            self.gate.recovered(host)
            self.db.update(
                page.key,
                status=state.SCAN,
                fmt="scanned PDF",
                machine_readable="no",
                detail=f"not read: needs human read (a scan, not fully read: {copy})",
                **updates,
            )
            return
        if ok:
            self._record_read(page, check, updates)
            return
        fail = check.failure or "other"
        code = check.status_code
        detail = "; ".join(check.reasons[-2:])[:300]
        if fail == "robots":
            self.gate.recovered(host)
            self.db.update(
                page.key,
                status=state.SKIPPED,
                fail="robots",
                detail="robots.txt does not allow automated access",
                **updates,
            )
        elif fail == "gated":
            self.gate.recovered(host)
            m = re.search(r"\('([^']+)'\)", " ".join(check.reasons))
            marker = m.group(1) if m else "login or captcha"
            self.db.update(
                page.key,
                status=state.GATED,
                fail="gated",
                detail=f"gated ({marker}): a person must open it",
                **updates,
            )
        elif fail == "scan":
            self.gate.recovered(host)
            self.db.update(
                page.key,
                status=state.SCAN,
                fmt="scanned PDF",
                machine_readable="no",
                fail="scan",
                detail="not read: needs human read (a scanned PDF; the site crawl does not send scans for reading)",
                **updates,
            )
        elif fail == "too_short":
            self.gate.recovered(host)
            title = _title(check.page_html or "", "")
            self.db.update(
                page.key,
                status=state.THIN,
                fail="too_short",
                title=title,
                words=check.words,
                machine_readable="yes",
                detail="opened, but with too little text to keep as a copy",
                **updates,
            )
            if check.page_html and page.depth < self.cfg.depth:
                self._follow(page, check.page_html, [])
        elif fail == "too_large":
            topic = self._is_topic([*page.link_types.split(","), *page.parent_types.split(",")])
            if topic:
                self.db.update(
                    page.key,
                    status=state.FAILED,
                    fail="too_large",
                    kind="big",
                    detail=detail,
                    **updates,
                )
            else:
                self.db.update(
                    page.key,
                    status=state.SKIPPED,
                    fail="too_large",
                    kind="big",
                    detail=f"not read: low relevance ({detail})",
                    **updates,
                )
        else:
            transient = (
                code in BACKOFF_STATUS or fail in ("network", "certificate", "blocked_status")
            ) and code not in DEAD_STATUS
            if code in BACKOFF_STATUS:
                self.gate.slow_down(host)
            if fail == "network":  # no connection or a timeout: the host may be down
                self.gate.failures[host] += 1
            else:  # it answered (an HTTP 500 or 404 on one address, a thin page ...): not "the host is down"
                self.gate.failures[host] = 0
            if transient and page.attempts == 0 and seconds < SLOW_FAILURE:
                self.db.update(
                    page.key,
                    phase=RETRY_PHASE,
                    detail=f"will retry once: {fail}",
                    fail=fail,
                    **updates,
                )
                return
            self.db.update(page.key, status=state.FAILED, fail=fail, detail=detail, **updates)

    def _record_read(self, page: Page, check: AccessCheck, updates: dict) -> None:
        self.gate.recovered(page.host)
        text = _read_text(check.content_path or "")
        html = ""
        snap = check.snapshot_path or ""
        if snap.endswith(".html"):
            try:
                html = Path(snap).read_text(encoding="utf-8", errors="replace")
            except OSError:
                html = ""
        title = _title(html, text)
        heading = pages.heading_of(html, text)
        # the body is not used: every page of a site starts with the same menu, which would type it as
        # everything. The link text, the page title and its first heading are.
        typed = pages.classify("" if page.depth == 0 else page.anchor, page.url, title, heading)
        types = [t for t in dict.fromkeys([*page.link_types.split(","), *typed.types]) if t]
        topic = self._is_topic(types)
        fmt = {".pdf": "PDF", ".xlsx": "Excel", ".csv": "Excel", ".docx": "Word"}.get(
            Path(snap).suffix.lower(), "HTML" if snap.endswith(".html") else page.fmt
        )
        if pages.looks_like_pdf(page.url) and fmt == "HTML" and not snap.endswith(".html"):
            fmt = "PDF"
        if marks.is_claude_read(check.copy_type):
            fmt = "scanned PDF"
        pub, upl = _dates(page.url, html, text)
        self.fetched += 1
        if page.phase == 0:
            self.priority_used += 1
        self.db.update(
            page.key,
            status=state.DONE,
            fail="",
            detail="",
            title=title,
            words=check.words,
            fmt=fmt,
            machine_readable="no" if fmt == "scanned PDF" else "yes",
            content_path=check.content_path or "",
            snapshot_path=snap,
            page_types=",".join(types),
            topic=int(topic),
            pub_date=pub,
            upload_date=upl,
            period=pages.period_covered(f"{title}\n{heading}\n{text[:600]}"),
            **updates,
        )
        # saturation: a page that is neither typed as a topic page nor linked as one
        low_rel = page.rel < 3.0
        self.no_topic_run = 0 if topic or not low_rel else self.no_topic_run + 1
        if html and page.depth < self.cfg.depth + self.cfg.doc_extra_depth:
            self._follow(page, html, types)

    def _follow(self, page: Page, html: str, types: list[str]) -> None:
        base = page.final_url or page.url
        links = pages.extract(html, base, self.hosts, self.rules)
        scan = pages.find_pagers(html, base, self.hosts, self.rules)
        pager_keys = {norm_key(u) for u, _ in scan.follow}  # a pager link is not an ordinary link: no depth
        prio = page.depth == 0 or page.phase == 0
        before = self.db.count()
        fresh = [
            lk for lk in links if norm_key(lk.url) not in pager_keys and not self.db.has(norm_key(lk.url))
            and page.depth + 1 <= self.cfg.depth + (self.cfg.doc_extra_depth if pages.format_of(lk.url) != "HTML" else 0)
        ]  # fmt: skip
        decisions = self._decide_page(fresh, page)
        for link in links:
            if norm_key(link.url) in pager_keys:
                continue
            self._enqueue(
                link, page, types, priority=prio or bool(link.typed.types), decision=decisions.get(link.url)
            )
        if scan.any:
            self._pagers(page, scan, types, self.db.count() - before)

    def _pagers(self, page: Page, scan: "pages.Pagers", types: list[str], new_links: int) -> None:
        """Record the pagination a page shows and queue its pager links: at the page's own depth, up to the caps
        per list and per agency. A page reached along a pager chain that added no new link ends the chain. What
        was seen and not followed (a Load More, a pager with no link, a link cut by a cap) is marked open."""
        root = page.pager_root or page.key
        cut = 0
        if not (page.pager_root and new_links == 0):
            inherit = [t for t in dict.fromkeys([*types, *page.link_types.split(",")]) if t]
            for url, text in scan.follow:
                key = norm_key(url)
                if self.db.has(key):
                    continue
                if (
                    self.db.count("pager_root=?", (root,)) >= self.cfg.pager_per_list
                    or self.db.count("pager_root!=''") >= self.cfg.pager_per_agency
                ):
                    cut += 1
                    continue
                self.db.add(
                    Page(
                        key=key,
                        url=url,
                        host=site_of(url),
                        depth=page.depth,  # the depth does not grow along a pager chain
                        parent=page.url,
                        anchor=f"pager: {text}",
                        phase=page.phase if page.phase in (0, 1) else 1,
                        link_types=",".join(inherit),
                        parent_types=page.parent_types,
                        rel=page.rel,
                        seq=self.db.next_seq(),
                        pager_root=root,
                    )
                )
        self.db.update(
            page.key,
            pager=",".join(scan.kinds),
            pager_open=int(scan.open or cut > 0),
            pager_cut=cut,
        )

    # -- the loop -----------------------------------------------------------------------------------
    def _split_caps(self) -> bool:
        return self.cfg.parent_pages > 0 or self.cfg.doc_pages > 0

    def _full_kinds(self) -> list[str]:
        """The kinds whose own cap is full ("page" = HTML parents, "doc" = documents). Only with the decision caps."""
        full = []
        if self.cfg.parent_pages > 0 and self.db.count("status=? AND kind=?", (state.DONE, "page")) >= self.cfg.parent_pages:
            full.append("page")
        if self.cfg.doc_pages > 0 and self.db.count("status=? AND kind=?", (state.DONE, "doc")) >= self.cfg.doc_pages:
            full.append("doc")
        return full

    def _cap_text(self, kinds) -> str:
        """The stop reason for these full kinds. The words "parent cap" and "document cap" are shown in Coverage."""
        parts = []
        if "page" in kinds:
            parts.append(f"the parent cap of {self.cfg.parent_pages} HTML pages was reached")
        if "doc" in kinds:
            parts.append(f"the document cap of {self.cfg.doc_pages} documents was reached")
        return "; ".join(parts)

    def _open_kinds(self) -> tuple[str, ...] | None:
        """The kinds the crawl may still open; None = all (the old behaviour, and when no decision cap is full)."""
        if not self._split_caps():
            return None
        full = self._full_kinds()
        return tuple(k for k in ("page", "doc") if k not in full) if full else None

    def _caps(self) -> str:
        if self._split_caps():
            full = self._full_kinds()
            active = [k for k, n in (("page", self.cfg.parent_pages), ("doc", self.cfg.doc_pages)) if n > 0]
            if full and all(k in full for k in active):
                return self._cap_text(full)
        elif self.db.count("status=?", (state.DONE,)) >= self.cfg.pages:
            return f"the page cap of {self.cfg.pages} readable pages was reached"
        if self.clock() - self._t0 >= self.cfg.minutes * 60:
            return f"the time cap of {self.cfg.minutes:g} minutes was reached"
        if self.attempts >= self.cfg.attempts:
            return f"the cap of {self.cfg.attempts} fetch attempts was reached"
        return ""

    def _prune(self, batch: list[Page]) -> list[Page]:
        """Skip, with a reason, a page whose host has hit its request cap or has not answered (connection failures)."""
        keep = []
        for p in batch:
            if self.gate.requests[p.host] >= self.cfg.host_requests:
                self.db.update(
                    p.key,
                    status=state.SKIPPED,
                    fail="host cap",
                    detail=f"the request cap of {self.cfg.host_requests} for this host was reached",
                )
                self._stop = (
                    self._stop
                    or f"the request cap of {self.cfg.host_requests} for {p.host} was reached"
                )
            elif self.breaker_until.get(p.host, 0.0) > self.clock():
                self.breaker_hits[p.host] += 1
                self.db.update(
                    p.key,
                    status=state.FAILED,
                    fail="server error",
                    detail=(
                        f"server error: {SLOW_BREAKER} slow failures in a row on this host "
                        f"({SLOW_FAILURE:g} s or more each); not tried for {BREAKER_PAUSE / 60:g} minutes"
                    ),
                )
            elif self.gate.failures[p.host] >= CIRCUIT_BREAKER:
                self.db.update(
                    p.key,
                    status=state.SKIPPED,
                    fail="host unreachable",
                    detail=f"{CIRCUIT_BREAKER} connection failures or timeouts in a row on this host; not asked again in this run",
                )
                self._stop = (
                    self._stop
                    or f"{p.host}: {CIRCUIT_BREAKER} connection failures or timeouts in a row; not asked again in this run"
                )
            else:
                keep.append(p)
        return keep

    def run(self) -> CrawlResult:
        self._t0 = self.clock()
        self._last_report = self._t0
        self._stop = ""  # a second run (after corroboration found more pages) starts with its own stop reason
        self.no_topic_run = 0
        self.attempts = 0
        home = self.db.get("home")
        if home and norm_key(home) != norm_key(self.home):
            self._reset()  # the website changed (a person's decision): start again
        self.db.set("home", self.home)
        self.db.set("hosts", sorted(self.hosts))
        home_page = self._seed()
        if not self.db.get("seeded"):
            self._plant(home_page)
        self._requeue_for_resume()
        prior = self.db.get("elapsed", 0.0)
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.workers)) as pool:
            while True:
                self._stop = self._stop or self._caps()
                if self._stop:
                    break
                if self.priority_used >= self.cfg.priority_pages:
                    self._demote_priority()
                open_kinds = self._open_kinds()
                batch = self.db.next_queued(self.cfg.workers, kinds=open_kinds)
                if not batch:
                    full = self._full_kinds() if open_kinds is not None else []
                    waiting = full and self.db.count(
                        f"status=? AND kind IN ({','.join('?' * len(full))})", (state.QUEUED, *full)
                    )
                    self._stop = self._cap_text(full) if waiting else "queue exhausted"
                    break
                if (
                    batch[0].rel < 3.0
                    and batch[0].phase != RETRY_PHASE
                    and self.no_topic_run >= self.cfg.saturation
                ):
                    self._stop = "saturated"
                    break
                if self.cfg.link_map:
                    batch = self._list_documents(batch)
                batch = self._prune(batch)
                if not batch:
                    if self._stop:
                        break
                    continue
                results = list(pool.map(self._fetch_one, batch))
                for page, (check, seconds, _waited) in zip(batch, results, strict=True):
                    self._record(page, check, seconds)
                self._report()
        seconds = self.clock() - self._t0
        self.db.set("elapsed", prior + seconds)
        breakdown = {k: round(v, 1) for k, v in self.time.items()}
        breakdown["waiting for the host (crawl delay, back-off)"] = round(self.gate.slept, 1)
        breakdown["wall clock"] = round(seconds, 1)
        self.db.set("time_breakdown", breakdown)
        stop = self._stop or "queue exhausted"
        if self.decider is not None:
            fallback = [] if self.above else list(decide.FALLBACK_STEPS)
            self.db.set(
                "link_decider",
                {"decided": self.decided, "above_threshold": self.above, "fallback": fallback},
            )
        cov = coverage.evaluate(
            self.db,
            self.rules,
            self.cfg,
            stop,
            self.gate,
            self.hosts,
            self.fetched,
            self.attempts,
            prior + seconds,
        )
        cov.time_breakdown = breakdown
        self.db.set("coverage", cov.to_dict())
        return CrawlResult(
            coverage=cov,
            stop_reason=stop,
            seconds=seconds,
            attempts=self.attempts,
            fetched=self.fetched,
        )

    def _list_documents(self, batch: list[Page]) -> list[Page]:
        """Link map: a document (PDF, Excel, Word) stays a listed link; it is not downloaded. The rest go on."""
        keep = []
        for p in batch:
            if p.kind == "doc":
                self.db.update(
                    p.key,
                    status=state.UNSUPPORTED,
                    detail="listed in the link map; the document was not downloaded",
                    seq=self.db.next_seq() if p.seq == 0 else p.seq,
                )
            else:
                keep.append(p)
        return keep

    def stats(self) -> dict:
        """What a progress line says: minutes so far, pages read, links seen, links still waiting."""
        return {
            "minutes": round((self.clock() - self._t0) / 60, 1),
            "pages_read": self.db.count("status IN (?, ?)", (state.DONE, state.THIN)),
            "links_seen": self.db.count(),
            "waiting": self.db.count("status=?", (state.QUEUED,)),
        }

    def _report(self) -> None:
        if self.progress is not None and self.clock() - self._last_report >= self.progress_every:
            self._last_report = self.clock()
            self.progress(self.stats())

    def _demote_priority(self) -> None:
        with self.db._lock:
            self.db._db.execute(
                "UPDATE pages SET phase=1 WHERE status=? AND phase=0", (state.QUEUED,)
            )
            self.db._db.commit()

    def _requeue_for_resume(self) -> None:
        """A resumed crawl: scans are tried again (a scan-reading run may have read them since); pages that
        were left in the retry phase stay queued. Pages already read are never fetched again."""
        for p in self.db.pages("status=?", (state.SCAN,)):
            self.db.update(p.key, status=state.QUEUED, phase=RETRY_PHASE, attempts=0)
        self.priority_used = self.db.count("phase=0 AND status=?", (state.DONE,))
        self.fetched = 0

    def _reset(self) -> None:
        with self.db._lock:
            self.db._db.execute("DELETE FROM pages")
            self.db._db.execute("DELETE FROM meta")
            self.db._db.commit()
