"""The link map: every link of an agency's own website, by code only. No model, no assessor, no paid call.

It uses the site crawler (crawl/crawler.py, `CrawlConfig.link_map`) with the caps lifted but the politeness kept:
robots.txt, the Crawl-delay, the back-off after 429 and 5xx, 2 workers per host. It follows the sitemap (and every
Sitemap line of robots.txt, compressed files too), the menus, every link, and the pagers. A document (PDF, Excel,
Word) is listed, not downloaded. The only stop besides "queue exhausted" is a time stop (default 120 minutes per
agency), and the stop reason is written in the file.

The map goes to `<city folder>/crawl/<id>.map.json`; the crawl's own state goes to `<id>.map.db` beside it (so a
stopped map resumes, and the agency's normal crawl state `<id>.db` is never touched). The start is the confirmed
home page only: Citation Sheet rows are NOT used as seeds, so the map is not shaped by what anyone cited.
Nothing here knows a city, an agency or a domain.
"""

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from asics_agent.crawl import pages as pages_mod
from asics_agent.crawl import seeds as seeds_mod
from asics_agent.crawl.crawler import CrawlConfig, Crawler
from asics_agent.crawl.state import CrawlState
from asics_agent.links.accessibility import crawl_delay, site_of
from asics_agent.links.fetch_chain import ChainTools

TIME_STOP_MINUTES = 120.0
DEPTH = 8
BIG = 10**9  # "no cap"
MAP_NAME = "{id}.map.json"


@dataclass
class MapAgency:
    id: str
    name: str
    home: str
    city: str
    folder: Path  # the city folder of the run


@dataclass
class Skipped:
    id: str
    reason: str


@dataclass
class Agencies:
    todo: list[MapAgency] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


def city_folders(run_dir: Path) -> list[Path]:
    root = Path(run_dir) / "Parastatal" / "cities"
    return sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def agencies_of_run(run_dir: Path | str, city: str | None = None) -> Agencies:
    """The agencies of a saved run whose website is CONFIRMED (Parastatals sheet: Website Status = confirmed,
    Include? not "No", an http address). The workbook is opened read only. Others are listed with the reason."""
    out = Agencies()
    for folder in city_folders(Path(run_dir)):
        if city and folder.name.lower() != city.lower():
            continue
        book = next(iter(sorted(folder.glob("*_Sources.xlsx"))), None)
        if book is None:
            continue
        wb = load_workbook(book, read_only=True, data_only=True)
        try:
            sheet = next(n for n in wb.sheetnames if n.lower().startswith("parastatal"))
            rows = list(wb[sheet].iter_rows(values_only=True))
        finally:
            wb.close()
        head = [str(c or "").strip() for c in rows[0]]
        for r in rows[1:]:
            row = dict(zip(head, r, strict=False))
            pid = str(row.get("Parastatal ID") or "").strip()
            if not pid:
                continue
            home = str(row.get("Official Website") or "").strip()
            status = str(row.get("Website Status") or "").strip().lower()
            if str(row.get("Include?") or "Yes").strip().lower() == "no":
                out.skipped.append(Skipped(pid, "not included"))
            elif not home.startswith("http"):
                out.skipped.append(Skipped(pid, "no website address"))
            elif status != "confirmed":
                out.skipped.append(Skipped(pid, f"website is not confirmed (status: {status or 'blank'})"))
            else:
                out.todo.append(MapAgency(pid, str(row.get("Parastatal Name") or pid), home, folder.name, folder))
    return out


def map_path(folder: Path, agency_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", agency_id) or "agency"
    return Path(folder) / "crawl" / MAP_NAME.format(id=safe)


def link_map_config(minutes: float = TIME_STOP_MINUTES, depth: int = DEPTH) -> CrawlConfig:
    """Every cap lifted except the time stop and the depth (a depth is needed: a site can link forever)."""
    return CrawlConfig(
        pages=BIG, minutes=minutes, attempts=BIG, depth=depth, priority_pages=BIG, saturation=BIG,
        host_requests=BIG, workers=2, pager_per_list=BIG, pager_per_agency=BIG, link_map=True,
    )  # fmt: skip


def link_rows(db: CrawlState) -> list[dict]:
    """One row per distinct address the crawl met, in the order it met them."""
    out = []
    for p in db.pages():
        language = pages_mod.language_of(p.anchor) if p.depth else ""
        out.append({
            "url": p.url,
            "anchor": p.anchor,
            "depth": p.depth,
            "parent": p.parent,
            "language": language,
            "non_english": bool(p.non_english),
            "in_menu": bool(p.in_menu),
            "kind": p.kind,
            "format": p.fmt,
            "status": p.status,
            "found_by": p.seed or ("pager" if p.pager_root else ("home" if p.depth == 0 else "link")),
            "title": p.title,
            "detail": p.detail,
        })  # fmt: skip
    return out


def write_map(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def build_map(agency: MapAgency, db: CrawlState, *, stop_reason: str, started: str, seconds: float, minutes_cap: float, sitemap_urls: int, depth_cap: int) -> dict:
    rows = link_rows(db)
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {
        "agency": agency.id,
        "name": agency.name,
        "city": agency.city,
        "home": agency.home,
        "started": started,
        "finished": datetime.now().isoformat(timespec="seconds"),
        "minutes": round(seconds / 60, 1),
        "time_stop_minutes": minutes_cap,
        "depth_cap": depth_cap,
        "stop_reason": stop_reason,
        "complete": stop_reason == "queue exhausted",
        "sitemap_urls": sitemap_urls,
        "links_seen": len(rows),
        "by_status": by_status,
        "in_menu": sum(r["in_menu"] for r in rows),
        "non_english": sum(r["non_english"] or r["language"] not in ("english", "") for r in rows),
        "documents": sum(r["kind"] == "doc" for r in rows),
        "links": rows,
    }  # fmt: skip


def crawl_link_map(
    settings,
    agency: MapAgency,
    *,
    client,
    cache_dir: Path,
    cache_root: Path | None = None,
    minutes: float = TIME_STOP_MINUTES,
    depth: int = DEPTH,
    progress: Callable[[str], None] = print,
    tools: ChainTools | None = None,
    fetch=None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    progress_every: float = 60.0,
) -> dict:
    """Map one agency; returns the map document (also written to its map.json, partial or complete)."""
    from asics_agent.crawl import run as crawl_run  # chain_fetcher, head_probe

    started = datetime.now().isoformat(timespec="seconds")
    t0 = clock()
    db = CrawlState(Path(agency.folder) / "crawl" / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', agency.id)}.map.db")
    home = crawl_run.start_url(agency.home)
    if fetch is None:
        tools = tools or ChainTools(cache_root=cache_root)
        fetch = crawl_run.chain_fetcher(
            settings, client, cache_dir, official_hosts={site_of(home)}, own_hosts={site_of(home)}, tools=tools
        )
    sitemap = []
    if not db.get("seeded"):
        sitemap = seeds_mod.sitemap_seeds(
            client, home, settings.user_agent, max_urls=BIG, max_files=1000, read_gz=True
        )
        db.set("sitemap_count", len(sitemap))
    prefix = f"[{agency.id}]"
    crawler = Crawler(
        db, home, set(), fetch, link_map_config(minutes, depth), seeds=sitemap,
        head=crawl_run.head_probe(client, settings.user_agent),
        delay_for=lambda url: crawl_delay(url, settings.user_agent),
        decider=None, clock=clock, sleep=sleep, progress_every=progress_every,
        progress=lambda s: progress(
            f"{prefix} {s['minutes']:g} min: {s['pages_read']} pages read, {s['links_seen']} links seen, {s['waiting']} waiting"
        ),
    )  # fmt: skip
    stop = "interrupted"
    try:
        stop = crawler.run().stop_reason
    finally:  # a map is written even when the run is stopped by hand
        doc = build_map(
            agency, db, stop_reason=stop, started=started, seconds=clock() - t0, minutes_cap=minutes,
            sitemap_urls=int(db.get("sitemap_count", 0) or 0), depth_cap=depth,
        )  # fmt: skip
        write_map(map_path(agency.folder, agency.id), doc)
        db.close()
    progress(f"{prefix} done: {doc['links_seen']} links seen in {doc['minutes']:g} min. Stop: {stop}.")
    return doc
