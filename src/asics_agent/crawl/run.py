"""Running a crawl for one agency, and the rows of the Site Pages sheet.

`crawl_agency` is what Step 1 and `scripts/crawl_site.py` call. It builds the fetcher from the fetch
chain, opens (or resumes) the agency's crawl state in `<workspace>/crawl/<id>.db`, runs the crawler and
returns its result. Nothing here knows a city, a State, an agency or a domain.
"""

import dataclasses
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from asics_agent.crawl import corroborate as corroborate_mod
from asics_agent.crawl import coverage, decide
from asics_agent.crawl import seeds as seeds_mod
from asics_agent.crawl.crawler import CrawlConfig, Crawler, CrawlResult, Fetcher
from asics_agent.crawl.state import CrawlState
from asics_agent.links.accessibility import crawl_delay, site_of
from asics_agent.links.fetch_chain import ChainTools, check_url_staged, norm_key

SITE_PAGES_COLUMNS = (
    "URL", "Title", "Depth", "Page Type", "Format", "Machine-Readable?", "Publication Date", "Upload Date",
    "Period Covered", "Retrieval Date", "Copy Type", "Tags", "Shared Platform?", "Status", "Note", "Promotion",
    "Pagination",
)  # fmt: skip
# Added to the Site Pages sheet only when a crawl state holds decisions (the decision tool ran), so a run without the tool
# gives the same sheet as before.
DECISION_COLUMNS = ("Decision status", "Best question", "Questions kept")


@dataclass
class CrawlBudget:
    """One page and time budget for an agency's whole Step 1 crawl: the menu pass and the site crawl share it.

    The menu pages are handed to the site crawl as seeds and read again from the shared cache (no second
    request), so they count once toward the page cap, which is therefore the total. The time the menu pass
    used is taken off the minutes the site crawl may use."""

    pages: int
    minutes: float
    clock: Callable[[], float] = time.monotonic
    started: float = field(default=0.0)

    def __post_init__(self) -> None:
        self.started = self.clock()

    @property
    def elapsed_minutes(self) -> float:
        return (self.clock() - self.started) / 60

    @property
    def minutes_left(self) -> float:
        return max(0.0, self.minutes - self.elapsed_minutes)

    def deep_config(self, base: CrawlConfig) -> CrawlConfig | None:
        """The site crawl's caps, never above what is left of the budget; None when no time is left."""
        if self.minutes_left < 0.1:
            return None
        return dataclasses.replace(
            base, pages=min(base.pages, self.pages), minutes=min(base.minutes, self.minutes_left)
        )


def crawl_limits(settings) -> tuple[int, float]:
    """(pages, minutes) of the shared Step 1 crawl budget. With the decision tool on: HTML pages + documents and the
    120-minute crawl time; otherwise exactly the two old settings."""
    if getattr(settings, "site_decisions", False):
        return (
            int(settings.site_crawl_parent_pages) + int(settings.site_crawl_doc_pages),
            float(settings.site_decisions_crawl_minutes),
        )
    return settings.site_crawl_pages, settings.site_crawl_minutes


def state_path(workspace: Path | str, parastatal_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", parastatal_id) or "agency"
    return Path(workspace) / "crawl" / f"{safe}.db"


def chain_fetcher(
    settings,
    client: httpx.Client,
    cache_dir: Path,
    *,
    official_hosts: frozenset[str] | set[str] = frozenset(),
    own_hosts: frozenset[str] | set[str] = frozenset(),
    tools: ChainTools | None = None,
) -> Fetcher:
    """The only way the crawler gets a page: the staged fetch chain (plain HTTP, retries and variants,
    browser render, Wayback), with the shared cache, the failure cache, robots.txt and the scan queue."""

    def fetch(url: str):
        return check_url_staged(
            url,
            client,
            Path(cache_dir),
            settings.user_agent,
            official_hosts=official_hosts,
            settings=settings,
            tools=tools,
            own_hosts=own_hosts,
        )

    return fetch


def start_url(url: str) -> str:
    """Where the crawl starts. An address that is a file (a PDF an agency's record happens to hold as its
    "website") is not a home page: the crawl starts at the root of its site instead."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    path = parts.path.lower()
    if re.search(r"\.[a-z0-9]{2,5}$", path) and not path.endswith(
        (".html", ".htm", ".php", ".aspx", ".asp", ".jsp")
    ):
        return f"{parts.scheme}://{parts.netloc}/"
    return url


def head_probe(client: httpx.Client, user_agent: str):
    """A HEAD request for a document, before it is downloaded: (size in bytes or None, content type, state).
    robots.txt is checked first; a server that refuses HEAD answers "error" and the document is fetched."""
    from asics_agent.links.accessibility import _robots_allows

    def head(url: str):
        try:
            if not _robots_allows(client, url, user_agent):
                return None, "", "robots"
            response = client.head(url, follow_redirects=True, timeout=20)
        except httpx.HTTPError:
            return None, "", "error"
        if response.status_code >= 400:
            return None, "", "error"
        length = response.headers.get("content-length", "")
        return (
            int(length) if length.isdigit() else None,
            response.headers.get("content-type", "").split(";")[0].strip().lower(),
            "ok",
        )

    return head


def crawl_agency(
    settings,
    workspace: Path | str,
    parastatal_id: str,
    home_url: str,
    hosts: set[str] | frozenset[str],
    fetch: Fetcher,
    *,
    config: CrawlConfig | None = None,
    client: httpx.Client | None = None,
    citation_urls: list[str] | None = None,
    web_search=None,
    corroborate: bool = True,
    **crawler_args,
) -> tuple[CrawlResult, CrawlState]:
    """Crawl (or resume) one agency's site. `hosts`: the agency's own listed hosts besides the home page's.

    Seeds: sitemap.xml and the robots.txt Sitemap lines (when `client` is given), and `citation_urls`, the agency's
    Citation Sheet URLs on its own hosts (human-verified rows included). When the crawl ends with a priority page
    type missing, the corroboration check runs (crawl/corroborate.py); a page it finds is read by one more run."""
    db = CrawlState(state_path(workspace, parastatal_id))
    home_url = start_url(home_url)
    crawler_args.setdefault("delay_for", lambda url: crawl_delay(url, settings.user_agent))
    cfg = config or CrawlConfig.from_settings(settings)
    all_hosts = {site_of(home_url), *hosts} - {""}
    seeds = list(crawler_args.pop("seeds", None) or [])
    sitemap_urls: list[str] = []
    if client is not None:
        crawler_args.setdefault("head", head_probe(client, settings.user_agent))
        if not db.get("seeded"):
            sm = seeds_mod.sitemap_seeds(client, home_url, settings.user_agent)
            seeds += sm
            sitemap_urls = [x.url for x in sm]
            db.set("sitemap_urls", sitemap_urls)
    sitemap_urls = sitemap_urls or db.get("sitemap_urls", []) or []
    seeds += seeds_mod.citation_seeds(citation_urls or [], all_hosts)
    name = getattr(settings, "link_decider", "rules")
    crawler_args.setdefault("decider", None if name == "off" else decide.make_decider(name))  # off = the old order
    crawler = Crawler(db, home_url, hosts, fetch, cfg, seeds=seeds, **crawler_args)
    result = crawler.run()
    cov = result.coverage
    if corroborate and client is not None and cov.priority_missing and not cov.reasons:
        home = db.page(norm_key(home_url))
        html = ""
        if home is not None and home.snapshot_path.endswith(".html"):
            try:
                html = Path(home.snapshot_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                html = ""
        found = corroborate_mod.run(
            db, client, html, home_url, all_hosts, cov.priority_missing, sitemap_urls,
            settings.user_agent, web_search,
        )  # fmt: skip
        if any(
            v["sitemap"] or v["site_search_found"] or v["web_search_found"] for v in found.values()
        ):
            result = crawler.run()  # read what the check found
            cov = result.coverage
        cov.corroboration = {k: v for k, v in found.items() if k in cov.priority_missing}
        db.set("coverage", cov.to_dict())
    elif cov.priority_missing:
        cov.corroboration = {}
    return result, db


def load_coverage(workspace: Path | str, parastatal_id: str) -> coverage.Coverage | None:
    """The coverage recorded by the last crawl of this agency, or None when it has not been crawled."""
    path = state_path(workspace, parastatal_id)
    if not path.exists():
        return None
    db = CrawlState(path)
    try:
        data = db.get("coverage")
    finally:
        db.close()
    return coverage.Coverage.from_dict(data) if data else None


def decision_cells(d: dict | None) -> list:
    """Decision status, Best question, Questions kept for one page (blank when the tool did not look at it)."""
    if not d:
        return ["", "", ""]
    if d["status"] != "decided":
        return [f"{d['status']}: {d['detail']}".strip(": ") if d["detail"] else d["status"], "", ""]
    best = f"{d['best_code']} ({d['best_p']:.2f})" if d["best_code"] else ""
    status = {1: "decided, kept", 2: "decided, kept, not assessed (cap)"}.get(d["kept"], "decided, not kept")
    return [status + ("; first part only" if d["cut"] else ""), best, d["kept_codes"]]


def site_page_rows(
    db: CrawlState, rules=None, shared_hosts: set[str] | frozenset[str] = frozenset(), with_decisions: bool | None = None
) -> list[list]:
    """The rows of the Site Pages sheet, one per page the crawl knows, in the order it met them. With the decision tool's
    results in the state (`with_decisions` None = look), three more columns follow: DECISION_COLUMNS."""
    from asics_agent.crawl import pages

    rules = rules or pages.load_rules()
    out = []
    decisions = db.decisions()
    if with_decisions is None:
        with_decisions = bool(decisions)
    children: dict[str, int] = {}
    for p in db.pages():
        if p.pager_root:
            children[p.pager_root] = children.get(p.pager_root, 0) + 1
    for p in db.pages():
        types = ", ".join(rules.label(t) for t in p.types) or ", ".join(
            rules.label(t) for t in p.link_types.split(",") if t
        )
        note = p.detail
        if p.non_english:
            note = f"non-English link ({p.via or 'unclassified'}); {note}".strip("; ")
        if p.pager_root:
            note = f"via pager; {note}".strip("; ")
        out.append([
            p.url, p.title or p.anchor, p.depth, types, p.fmt, p.machine_readable or ("yes" if p.fmt == "HTML" else ""),
            p.pub_date, p.upload_date, p.period, p.retrieved, p.copy_type, p.tags,
            "yes" if p.host in shared_hosts else "", p.status, note, p.promotion,
            coverage.pagination_cell(p, children),
            *(decision_cells(decisions.get(p.key)) if with_decisions else []),
        ])  # fmt: skip
    return out
