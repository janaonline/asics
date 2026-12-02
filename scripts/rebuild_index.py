"""Rebuild the local search index (outputs/_cache/index/index.db) from every saved crawl and Citation Sheet copy.

uv run python scripts/rebuild_index.py            # rebuild from every city folder under outputs/
uv run python scripts/rebuild_index.py --search BWSSB "annual report 2023"   # try a search afterwards

Read-only for everything except the index file. No model call, no network. The index is a cache: it is
git-ignored and can be deleted and rebuilt at any time.
"""

import argparse
from pathlib import Path

from asics_agent.cities import load_register
from asics_agent.config import get_settings
from asics_agent.crawl import index
from asics_agent.crawl.state import CrawlState


def city_folders(outputs: Path):
    """Every <outputs>/<category>/cities/<City>/ and <outputs>/cities/<City>/ that exists."""
    for cities in [*outputs.glob("*/cities"), outputs / "cities"]:
        if cities.is_dir():
            yield from (p for p in sorted(cities.iterdir()) if p.is_dir())


def crawl_documents(crawl_dir: Path, states: dict[str, str]):
    """The pages read by crawls kept outside outputs/ (<crawl_dir>/<City>/crawl/<agency>.db)."""
    for city in sorted(p for p in crawl_dir.iterdir() if p.is_dir()):
        for db_path in sorted((city / "crawl").glob("*.db")):
            db = CrawlState(db_path)
            try:
                yield from index.documents_from_crawl(
                    db, db_path.stem, states.get(city.name.lower(), ""), city.name
                )
            finally:
                db.close()


def _own_hosts(book: Path, parastatals) -> dict[str, set[str]]:
    """{agency id: the hosts of its own site} from its Official Website (and the hosts of its website rows)."""
    from asics_agent.links.accessibility import site_of

    return {p.id: {site_of(p.official_website)} - {""} for p in parastatals}


def documents(outputs: Path, states: dict[str, str]):
    from asics_agent.sources_workbook import read_sources_workbook

    for city in city_folders(outputs):
        state_name = states.get(city.name.lower(), "")
        for db_path in sorted((city / "crawl").glob("*.db")):
            db = CrawlState(db_path)
            try:
                yield from index.documents_from_crawl(db, db_path.stem, state_name, city.name)
            finally:
                db.close()
        for book in sorted(city.glob("ASICS_*_Sources.xlsx")):
            try:
                parastatals, sources, _issues = read_sources_workbook(book, city / "evidence")
            except Exception:  # an unreadable workbook is skipped, not fatal
                continue
            own = _own_hosts(book, parastatals)
            for s in sources:
                if s.content_path and Path(s.content_path).exists():
                    text = Path(s.content_path).read_text(encoding="utf-8", errors="replace")
                    yield index.Document(
                        s.url, text, s.parastatal_id, state_name, s.title, s.copy_type, city.name,
                        index.origin_of(s.url, own.get(s.parastatal_id, set())),
                    )  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--outputs", type=Path, default=None, help="the outputs folder (default: the app's)"
    )
    ap.add_argument(
        "--crawl",
        type=Path,
        action="append",
        default=[],
        help="a folder of crawl states to index too",
    )
    ap.add_argument("--search", nargs=2, metavar=("AGENCY", "TERMS"))
    ap.add_argument(
        "--city",
        default="",
        help="with --search: the agency's city (an agency code alone can mean two)",
    )
    ap.add_argument("--state", default="")
    ap.add_argument(
        "--origin",
        default="",
        choices=["", *index.ORIGINS],
        help="with --search: one kind of source",
    )
    args = ap.parse_args()
    settings = get_settings()
    outputs = args.outputs or settings.outputs_root or settings.outputs_dir
    cities, _ = load_register(settings.city_register)
    states = {c.name.lower(): c.state for c in cities.values()}
    idx = index.open_index(outputs)
    import itertools

    n = idx.rebuild(
        itertools.chain(
            documents(outputs, states), *(crawl_documents(c, states) for c in args.crawl)
        )
    )
    print(f"Indexed {n} passages: {idx.stats()}  ({idx.path})")
    if args.search:
        for p in idx.search(
            args.search[1],
            agency=args.search[0],
            state=args.state,
            city=args.city,
            origin=args.origin,
            limit=5,
        ):
            print(
                f"{p.score:7.3f}  {p.url}  [{p.location}] {p.copy_type or '-'} ({p.city}/{p.state}/{p.agency}, {p.origin})\n         {p.text[:160]}"
            )
    idx.close()


if __name__ == "__main__":
    main()
