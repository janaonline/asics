"""How well the topic classification (crawl/pages.py, data/priority_pages.yaml) finds the pages humans cited.

uv run python scripts/topic_calibration.py --crawl scratch/crawl_check [--split dev|test|both] [--list-misses]

Read-only; no network, no model. For every human-cited page on an agency's own site (data/eval_set.yaml,
split dev or test) that the crawl met, the page is classified again from what the crawl stored (link text,
title, first heading) and counted as found when it is typed as a topic page. The keyword lists were
calibrated on the DEV split only; the TEST split is the honest number.
  recall            cited pages (in the crawl) classified as topic / cited pages in the crawl
  not in crawl      cited pages on the agency's site the crawl never met (classified by address only)
  topic share       topic pages / readable pages, per agency (small is good: a crawl that calls every page a
                    topic page can never be COMPLETE)
  cited share       human-cited pages / pages classified as topic: a floor for precision, because humans cite
                    only the few pages a question needed
"""

import argparse
from collections import defaultdict
from pathlib import Path

import yaml

from asics_agent.crawl import pages
from asics_agent.crawl.crawler import _read_text
from asics_agent.crawl.state import DONE, CrawlState
from asics_agent.links.accessibility import site_of
from asics_agent.links.fetch_chain import norm_key


def reclassify(p) -> pages.Typed:
    text = _read_text(p.content_path) if p.content_path else ""
    html = ""
    if p.snapshot_path.endswith(".html"):
        try:
            html = Path(p.snapshot_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    from asics_agent.crawl.crawler import _title

    title = p.title or _title(html, text)
    return pages.classify(
        "" if p.depth == 0 else p.anchor, p.url, title, pages.heading_of(html, text)
    )


def link_graph(db) -> dict[str, tuple[str, int]]:
    """{norm_key of a link: (the page that links to it, that page's depth)} from every page the crawl read."""
    from asics_agent.crawl.state import DONE as _DONE

    hosts = frozenset(db.get("hosts", []) or [])
    graph: dict[str, tuple[str, int]] = {}
    for pg in db.pages("status=?", (_DONE,)):
        if not pg.snapshot_path.endswith(".html"):
            continue
        try:
            html = Path(pg.snapshot_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for link in pages.extract(html, pg.final_url or pg.url, hosts):
            graph.setdefault(norm_key(link.url), (pg.url, pg.depth))
    return graph


def probe(url: str) -> str:
    """ "dead" for a 404/410/DNS failure, "alive" for an answer, "unreachable" for a timeout or refusal."""
    import httpx

    try:
        r = httpx.get(
            url,
            follow_redirects=True,
            timeout=25,
            verify=False,
            headers={"User-Agent": "Mozilla/5.0"},
        )
    except httpx.HTTPError:
        return "unreachable"
    return "dead" if r.status_code in (404, 410) else "alive"


def unreached(dbs, rows, splits, depth_cap: int = 3) -> list[tuple]:
    """[(split, agency, url, outcome, reason)] for every human-cited page on an agency's own site: how the crawl
    treated it. outcome "reached" (reason: how it was first found: a link, sitemap, citation sheet) or "not read"
    with the reason: page cap, time cap, depth, not linked, JavaScript, dead, or other (with the detail)."""
    from asics_agent.links import marks

    out, seen = [], set()
    graphs = {}
    for r in rows:
        if r["split"] not in splits:
            continue
        db = dbs.get((r["city"], r["parastatal"]))
        if not db:
            continue
        hosts = {p.host for p in db.pages()}
        graphs.setdefault(id(db), link_graph(db))
        graph = graphs[id(db)]
        cov = db.get("coverage") or {}
        stop = str(cov.get("stop_reason", ""))
        home = next((p for p in db.pages() if p.depth == 0), None)
        js_site = bool(home and marks.has(home.copy_type, marks.BROWSER))
        for u in r["human_sources"] or []:
            k = norm_key(u)
            if site_of(u) not in hosts or (r["split"], r["parastatal"], k) in seen:
                continue
            seen.add((r["split"], r["parastatal"], k))
            pg = db.page(k)
            if pg is not None and pg.status == DONE:
                out.append(
                    (
                        r["split"],
                        r["parastatal"],
                        u,
                        "reached",
                        pg.seed or ("link" if pg.parent else "start page"),
                    )
                )
                continue
            if pg is not None:
                why = {
                    "queued": (
                        "time cap"
                        if "time cap" in stop
                        else "page cap"
                        if "page cap" in stop
                        else "other (still queued: " + stop + ")"
                    ),
                    "failed": "dead"
                    if pg.fail in ("not_found", "http_404") or "404" in pg.detail
                    else f"other (failed: {pg.fail or pg.detail[:50]})",
                    "scan": "other (a scan, not read)",
                    "gated": "other (gated)",
                    "skipped": f"other ({pg.detail[:50]})",
                    "archived": "other (only an archived copy)",
                    "thin": "other (too little text)",
                    "unsupported": "other (format nothing can read)",
                }.get(pg.status, f"other ({pg.status})")
            elif k in graph:
                parent_url, parent_depth = graph[k]
                limit = depth_cap + (1 if pages.format_of(u) != "HTML" else 0)
                why = (
                    "depth"
                    if parent_depth + 1 > limit
                    else "page cap"
                    if "cap" in stop
                    else "other (linked but never queued)"
                )
            else:
                state = probe(u)
                why = (
                    "dead"
                    if state == "dead"
                    else "JavaScript"
                    if js_site
                    else "other (unreachable)"
                    if state == "unreachable"
                    else "not linked"
                )
            out.append((r["split"], r["parastatal"], u, "not read", why))
    return out


def load(crawl_dir: Path):
    dbs = {}
    for city_dir in sorted(p for p in crawl_dir.iterdir() if p.is_dir()):
        for db_path in sorted((city_dir / "crawl").glob("*.db")):
            dbs[(city_dir.name, db_path.stem)] = CrawlState(db_path)
    return dbs


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--crawl", type=Path, required=True)
    ap.add_argument("--split", default="both", choices=["dev", "test", "both"])
    ap.add_argument("--list-misses", action="store_true")
    ap.add_argument(
        "--unreached",
        action="store_true",
        help="list every cited page the crawl did not read, with the reason",
    )
    args = ap.parse_args()
    rows = yaml.safe_load(open("data/eval_set.yaml"))["rows"]
    dbs = load(args.crawl)
    topic = set(pages.load_rules().topic_codes)
    cited_keys = defaultdict(set)  # (city, agency) -> keys cited by anyone
    stats = defaultdict(lambda: defaultdict(int))
    misses = defaultdict(list)
    seen = set()
    for r in rows:
        db = dbs.get((r["city"], r["parastatal"]))
        if not db:
            continue
        hosts = {p.host for p in db.pages()}
        for u in r["human_sources"] or []:
            k = norm_key(u)
            cited_keys[(r["city"], r["parastatal"])].add(k)
            if site_of(u) not in hosts or (r["split"], k) in seen:
                continue
            seen.add((r["split"], k))
            s = stats[r["split"]]
            pg = db.page(k)
            if pg is None or pg.status != DONE:
                s["not in crawl"] += 1
                typed = pages.classify("", u)  # the address only
                s["not in crawl, address says topic"] += bool(set(typed.types) & topic)
                continue
            typed = reclassify(pg)
            s["in crawl"] += 1
            hit = bool(set(typed.types) & topic)
            s["topic"] += hit
            s["any type"] += bool(typed.types)
            if not hit:
                misses[r["split"]].append(
                    (r["parastatal"], r["question"], pg.anchor[:40], pg.title[:50], u[-70:])
                )
    for split in ("dev", "test"):
        if args.split not in (split, "both"):
            continue
        s = stats[split]
        n = s["in crawl"]
        print(
            f"{split.upper():4}: cited agency pages in the crawl {n}; typed as topic {s['topic']}"
            f" -> topic recall {s['topic'] / n:.0%} (typed as any known type, topic or not: {s['any type'] / n:.0%})"
            if n
            else f"{split.upper()}: none",
            f"| cited but never met by the crawl {s['not in crawl']} (address alone says topic: {s['not in crawl, address says topic']})",
        )
        if args.list_misses:
            for m in misses[split]:
                print("   miss:", *m, sep=" | ")
    if args.unreached:
        splits = {"dev", "test"} if args.split == "both" else {args.split}
        print("\nHuman-cited agency pages: how the crawl treated each (not read = never reached)")
        by = defaultdict(int)
        for split, agency, url, outcome, why in unreached(dbs, rows, splits):
            by[(split, outcome, why if outcome == "not read" else "reached")] += 1
            if outcome == "not read":
                print(f"  {split:4} {agency:8} {why:34} {url}")
        for (split, outcome, why), n in sorted(by.items()):
            print(f"  total {split} {outcome} {why}: {n}")
    print("\nTopic share and cited share, per agency (all readable pages):")
    for (city, agency), db in dbs.items():
        done = db.pages("status=?", (DONE,))
        if not done:
            print(f"  {city}/{agency}: no page read")
            continue
        t = [p for p in done if set(reclassify(p).types) & topic]
        cited = cited_keys[(city, agency)]
        print(
            f"  {city}/{agency}: {len(t)} of {len(done)} readable pages are topic ({len(t) / len(done):.0%});"
            f" human-cited among them {sum(p.key in cited for p in t)} of {len(t)}"
        )


if __name__ == "__main__":
    main()
