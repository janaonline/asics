"""Crawl one or more agencies' own websites with the real fetch chain, outside any Step run. No model call.

uv run python scripts/crawl_site.py --workspace scratch/crawl_check --city Bengaluru --city Bhubaneswar
uv run python scripts/crawl_site.py --workspace scratch/crawl_check --agency BWSSB --home https://bwssb.karnataka.gov.in/

The agencies and their websites are read from the city's Sources workbook (read-only; Parastatals sheet,
"Official Website"); nothing under outputs/ is written except the shared fetch cache outputs/_cache, which the
fetch chain always uses. The crawl state, a summary and the Site Pages rows go to --workspace. Agencies
on different hosts run in parallel; each host gets at most 2 requests at a time, robots.txt is obeyed.
A crawl that stopped on a cap resumes where it left off when the command is run again.
"""

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openpyxl import load_workbook

from asics_agent.config import get_settings
from asics_agent.crawl import run as crawl_run
from asics_agent.links.accessibility import make_http_client, site_of
from asics_agent.links.fetch_chain import begin_run


def agencies(settings, city: str) -> list[dict]:
    """[{id, name, home, hosts}] from the city's Sources workbook (read-only)."""
    from asics_agent.sources_workbook import sources_path, workspace_for

    path = sources_path(workspace_for(settings.outputs_dir, city), city)
    wb = load_workbook(path, read_only=True, data_only=True)
    sheet = next(n for n in wb.sheetnames if n.lower().startswith("parastatal"))
    rows = list(wb[sheet].iter_rows(values_only=True))
    head = [str(c or "").strip() for c in rows[0]]
    out = []
    for r in rows[1:]:
        row = dict(zip(head, r, strict=False))
        pid, home = str(row.get("Parastatal ID") or "").strip(), row.get("Official Website")
        link = str(home or "").strip()
        if pid and link.startswith("http") and str(row.get("Include?") or "Yes").lower() != "no":
            out.append(
                {
                    "id": pid,
                    "name": row.get("Parastatal Name"),
                    "home": link,
                    "city": city,
                    "hosts": [],
                    "hosts_extra": set(),
                    "cited": [],
                }
            )
    # the agency's own hosts: Citation Sheet rows typed as its website
    cit = next((n for n in wb.sheetnames if n.lower().startswith("citation")), None)
    if cit:
        crow = list(wb[cit].iter_rows(values_only=True))
        h = [str(c or "").strip() for c in crow[0]]
        for r in crow[1:]:
            d = dict(zip(h, r, strict=False))
            for a in out:  # every URL in the agency's Citation Sheet, human-verified rows included: crawl seeds
                if a["id"] == d.get("Parastatal") and d.get("Official URL"):
                    a["cited"].append(str(d["Official URL"]))
            if (
                "website" in str(d.get("Source Type") or "").lower()
                and str(d.get("Verification Status")) == "Verified"
            ):
                for a in out:
                    if a["id"] == d.get("Parastatal") and d.get("Official URL"):
                        a["hosts"].append(site_of(str(d["Official URL"])))
    return out


def one(settings, client, workspace: Path, a: dict) -> dict:
    cache = workspace / a["city"] / "evidence"
    own = frozenset({site_of(a["home"]), *a["hosts"]} - {""})
    fetch = crawl_run.chain_fetcher(
        settings, client, cache, official_hosts={site_of(a["home"])}, own_hosts=own
    )
    t0 = time.monotonic()
    result, db = crawl_run.crawl_agency(
        settings, workspace / a["city"], a["id"], a["home"], a["hosts_extra"], fetch, client=client,
        citation_urls=a.get("cited", []),
    )  # fmt: skip
    cov = result.coverage
    summary = {
        "city": a["city"], "agency": a["id"], "home": a["home"], "hosts": sorted(a["hosts_extra"]), "status": cov.status, "stop": result.stop_reason,
        "readable": cov.readable, "topic_pages": cov.topic_pages, "minutes": round((time.monotonic() - t0) / 60, 1),
        "attempts": result.attempts, "priority_found": cov.priority_found, "priority_missing": cov.priority_missing,
        "scans_blocking": cov.scans_blocking, "scans_low_relevance": cov.scans_not_read_low_relevance,
        "failed": len(cov.failed), "skipped": len(cov.skipped), "unvisited": cov.unvisited,
        "reasons": cov.reasons, "non_english_links": cov.non_english_links,
        "non_english_by": cov.non_english_by, "non_english_unclassified": cov.non_english_unclassified,
        "crawl_delay": cov.crawl_delay, "gated": cov.gated, "needs_human_read": len(cov.needs_human_read),
        "time_breakdown": cov.time_breakdown, "corroboration": cov.corroboration, "seeded": cov.seeded,
        "routes_found": cov.routes_found, "stop_reason_note": cov.note(), "topic_share": round(cov.topic_pages / max(1, len(db.pages())), 3),
        "topic_share_of_read": round(db.count("status=? AND topic=1", ("done",)) / max(1, cov.readable), 3),
    }  # fmt: skip
    db.close()
    (workspace / a["city"] / "crawl" / f"{a['id']}.summary.json").write_text(
        json.dumps(summary, indent=1)
    )
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--city", action="append", default=[])
    ap.add_argument(
        "--agency", action="append", default=[], help="only this agency id (repeatable)"
    )
    ap.add_argument("--home", help="the start page (default: the workbook's Official Website)")
    ap.add_argument(
        "--start",
        action="append",
        default=[],
        metavar="CITY/AGENCY=URL",
        help="a start page for this crawl only, instead of the workbook's (the workbook is not edited)",
    )
    ap.add_argument(
        "--host",
        action="append",
        default=[],
        metavar="CITY/AGENCY=HOST",
        help="another host of the agency's own to crawl, for this crawl only",
    )
    ap.add_argument("--minutes", type=float, help="time cap per agency (default: the setting)")
    args = ap.parse_args()
    import dataclasses

    settings = get_settings()
    if args.minutes:
        settings = dataclasses.replace(settings, site_crawl_minutes=args.minutes)
    todo = [a for c in args.city for a in agencies(settings, c)]
    if args.agency:
        todo = [a for a in todo if a["id"] in args.agency] or [
            {
                "id": args.agency[0],
                "name": args.agency[0],
                "home": args.home,
                "city": args.city[0] if args.city else "adhoc",
                "hosts": [],
                "hosts_extra": set(),
            }
        ]
    if args.home:
        for a in todo:
            a["home"] = args.home
    for a in todo:
        for item in args.start:
            key, _, url = item.partition("=")
            if key == f"{a['city']}/{a['id']}":
                a["home"] = url
        for item in args.host:
            key, _, host = item.partition("=")
            if key == f"{a['city']}/{a['id']}":
                a["hosts_extra"].add(host)
    begin_run()
    client = make_http_client(settings.user_agent, settings.http_timeout)
    with ThreadPoolExecutor(max_workers=max(1, len(todo))) as pool:
        for s in pool.map(lambda a: one(settings, client, args.workspace, a), todo):
            print(json.dumps(s))
    print(
        "Cache:",
        re.sub(r"\s+", " ", str((settings.outputs_root or settings.outputs_dir) / "_cache")),
    )


if __name__ == "__main__":
    main()
