"""Collect the full link map of each confirmed agency website of a saved run. Code only: no model, no assessor,
no paid call. It does make real web requests (the sites' own pages), politely: robots.txt, Crawl-delay, a
back-off after 429 and 5xx, 2 workers per host.

    uv run python scripts/crawl_link_map.py --run outputs/_eval_runs/bengaluru_20261221-144402
    uv run python scripts/crawl_link_map.py --run <run folder> --agency BWSSB --minutes 30
    uv run python scripts/crawl_link_map.py --run <run folder> --list        # only list the agencies, no request

Reads the Parastatals sheet of the run's Sources workbook (read only; only agencies whose Website Status is
"confirmed"). Writes, in the run's city folder, crawl/<id>.map.json (every link: anchor, address, depth, parent,
language, in_menu, ...) and the resumable state crawl/<id>.map.db. The agency's normal crawl state and every workbook
are untouched. Pages are cached in <run>/_cache. A progress line is printed every minute. The only stop besides "queue
exhausted" is the time stop (default 120 minutes per agency); the stop reason is written in the map file.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent.config import get_settings  # noqa: E402
from asics_agent.crawl import link_map  # noqa: E402
from asics_agent.links.accessibility import make_http_client  # noqa: E402
from asics_agent.links.fetch_chain import begin_run  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, required=True, help="a saved run folder (the one with Parastatal/cities/...)")
    ap.add_argument("--city", help="only this city of the run")
    ap.add_argument("--agency", action="append", default=[], help="only this agency id (repeatable)")
    ap.add_argument("--minutes", type=float, default=link_map.TIME_STOP_MINUTES, help="time stop per agency (default 120)")
    ap.add_argument("--depth", type=int, default=link_map.DEPTH, help=f"links followed from the home page (default {link_map.DEPTH})")
    ap.add_argument("--list", action="store_true", help="only list the agencies that would be mapped; no request")
    args = ap.parse_args()

    found = link_map.agencies_of_run(args.run, args.city)
    todo = [a for a in found.todo if not args.agency or a.id in args.agency]
    for a in todo:
        print(f"map  {a.city}/{a.id}  {a.home}")
    for s in found.skipped:
        print(f"skip {s.id}: {s.reason}")
    if args.list or not todo:
        if not todo:
            print("Nothing to map: no agency with a confirmed website.")
        return

    settings = get_settings()
    begin_run()
    client = make_http_client(settings.user_agent, settings.http_timeout)
    run_cache = args.run / "_cache"

    def one(a):
        return link_map.crawl_link_map(
            settings, a, client=client, cache_dir=run_cache / "map_pages" / a.id, cache_root=run_cache,
            minutes=args.minutes, depth=args.depth, progress=lambda line: print(line, flush=True),
        )  # fmt: skip

    with ThreadPoolExecutor(max_workers=len(todo)) as pool:  # agencies are on different hosts
        for doc, a in zip(pool.map(one, todo), todo, strict=True):
            print(json.dumps({k: doc[k] for k in ("agency", "links_seen", "minutes", "stop_reason", "complete")}))
            print("wrote", link_map.map_path(a.folder, a.id))


if __name__ == "__main__":
    main()
