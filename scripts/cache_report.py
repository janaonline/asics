"""Sizes in the shared cache (outputs/_cache) by type, and what a slimmer cache would save. Read-only.

uv run python scripts/cache_report.py [--crawl scratch/crawl_check] [--cache outputs/_cache]

Proposal printed at the end (nothing is deleted by this script): keep the text and the metadata of every page,
and keep the HTML or PDF copy only for topic pages and for pages a Citation Sheet row or an answer cites; drop
the copy of every other crawled page. A dropped copy can be fetched again.
"""

import argparse
from collections import Counter
from pathlib import Path

from asics_agent.config import get_settings
from asics_agent.crawl import pages
from asics_agent.crawl.state import DONE
from asics_agent.links.shared_cache import folder_for


def mb(n: int) -> str:
    return f"{n / 1024 / 1024:,.1f} MB"


def kind_of(path: Path) -> str:
    if path.name == "meta.json":
        return "metadata (meta.json)"
    if path.name.startswith("original"):
        return "original bytes of unreadable PDFs"
    return {
        ".txt": "extracted text (.txt)",
        ".html": "HTML copies",
        ".pdf": "PDF copies",
        ".xlsx": "Excel / Word / CSV copies",
        ".docx": "Excel / Word / CSV copies",
        ".csv": "Excel / Word / CSV copies",
    }.get(path.suffix.lower(), "other")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--cache", type=Path, default=None)
    ap.add_argument("--crawl", type=Path, default=None)
    args = ap.parse_args()
    settings = get_settings()
    cache = args.cache or ((settings.outputs_root or settings.outputs_dir) / "_cache")
    by = Counter()
    for sub in ("fetch", "scans", "index"):
        root = cache / sub
        if not root.exists():
            continue
        for f in root.rglob("*"):
            if f.is_file():
                by[(sub, kind_of(f) if sub == "fetch" else sub)] += f.stat().st_size
    total = sum(by.values())
    print(f"Cache {cache}: {mb(total)} in total")
    for (sub, kind), n in sorted(by.items(), key=lambda kv: -kv[1]):
        print(f"  {sub:6} {kind:40} {mb(n):>12}  {n / total:5.0%}")
    if not args.crawl:
        return
    from asics_agent.crawl.state import CrawlState

    topic = set(pages.load_rules().topic_codes)
    keep, drop, files = Counter(), Counter(), Counter()
    for db_path in sorted(args.crawl.glob("*/crawl/*.db")):
        db = CrawlState(db_path)
        for p in db.pages("status=?", (DONE,)):
            folder = folder_for(cache, p.url)
            if not folder.exists():
                continue
            copies = [
                f
                for f in folder.iterdir()
                if f.suffix.lower() in (".html", ".pdf", ".xlsx", ".docx", ".csv")
            ]
            size = sum(f.stat().st_size for f in copies)
            is_topic = bool(set(p.types) & topic)
            (keep if is_topic else drop)[p.fmt] += size
            files[is_topic] += len(copies)
        db.close()
    print("\nCopies (HTML, PDF, Excel, Word) of the pages the six crawls read:")
    for fmt in sorted(set(keep) | set(drop)):
        print(f"  {fmt:12} topic pages {mb(keep[fmt]):>10}   other pages {mb(drop[fmt]):>10}")
    print(
        f"  TOTAL        topic pages {mb(sum(keep.values())):>10}   other pages {mb(sum(drop.values())):>10}"
    )
    print(
        f"\nProposal: drop the copies of the other pages: saves {mb(sum(drop.values()))} "
        f"({files[False]} files), keeps text and metadata of every page."
    )


if __name__ == "__main__":
    main()
