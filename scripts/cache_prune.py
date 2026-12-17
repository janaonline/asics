"""What could be removed from the shared fetch cache (outputs/_cache/fetch) without losing a page's text.

uv run python scripts/cache_prune.py --crawl scratch/crawl_check3 [--cache outputs/_cache]        # dry run (default)
uv run python scripts/cache_prune.py --crawl scratch/crawl_check3 --apply                         # actually delete

DRY RUN BY DEFAULT: it reports and deletes nothing. Two kinds of file are candidates, only for pages some crawl
met, and only when the page is NOT a topic page and no Citation Sheet row cites it:
  1. original bytes of unreadable PDFs   (fetch/<key>/original.pdf: a scan or damaged PDF nobody has read)
  2. HTML and PDF copies of non-topic crawled pages that were read   (their extracted .txt and meta.json stay)
A removed copy can be fetched again. Topic pages, pages cited by any Sources workbook under --outputs and every
.txt/meta.json are always kept. --apply also refuses to run without --yes.
"""

import argparse
from collections import Counter
from pathlib import Path

from asics_agent.config import get_settings
from asics_agent.crawl import pages
from asics_agent.clean_run import is_eval_path
from asics_agent.crawl.state import DONE, SCAN, CrawlState
from asics_agent.links.fetch_chain import norm_key
from asics_agent.links.shared_cache import folder_for

COPY_EXT = (".html", ".pdf", ".xlsx", ".docx", ".csv")


def mb(n: int) -> str:
    return f"{n / 1024 / 1024:,.1f} MB"


def cited_keys(outputs: Path) -> set[str]:
    """norm_key of every URL in a Sources workbook under outputs/ (read-only)."""
    from asics_agent.sources_workbook import read_sources_workbook

    keys: set[str] = set()
    for book in outputs.glob("**/ASICS_*_Sources.xlsx"):
        if is_eval_path(book, outputs):  # a clean test run's workbook protects nothing in the real cache
            continue
        try:
            _, sources, _ = read_sources_workbook(book, book.parent / "evidence")
        except Exception:
            continue
        keys |= {norm_key(s.url) for s in sources if s.url}
    return keys


def candidates(cache: Path, crawl_dirs: list[Path], protected: set[str]):
    """[(path, size, why)] for every file the rules above would remove."""
    topic = set(pages.load_rules().topic_codes)
    out, seen = [], set()
    for crawl in crawl_dirs:
        for db_path in sorted(crawl.glob("*/crawl/*.db")):
            db = CrawlState(db_path)
            try:
                for p in db.pages():
                    if (
                        p.key in protected
                        or set(p.types) & topic
                        or set(p.link_types.split(",")) & topic
                    ):
                        continue
                    folder = folder_for(cache, p.url)
                    if not folder.exists() or folder in seen:
                        continue
                    seen.add(folder)
                    for f in folder.iterdir():
                        if f.name.startswith("original"):
                            if p.status != DONE:  # unreadable and never read
                                out.append(
                                    (
                                        f,
                                        f.stat().st_size,
                                        "original bytes of an unreadable PDF, not a topic page",
                                    )
                                )
                        elif f.suffix.lower() in COPY_EXT and p.status in (DONE, SCAN):
                            out.append(
                                (
                                    f,
                                    f.stat().st_size,
                                    f"{f.suffix[1:].upper()} copy of a non-topic crawled page",
                                )
                            )
            finally:
                db.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--cache", type=Path, default=None)
    ap.add_argument(
        "--outputs",
        type=Path,
        default=None,
        help="where the Sources workbooks are (default: the app's)",
    )
    ap.add_argument(
        "--crawl",
        type=Path,
        action="append",
        required=True,
        help="a folder of crawl states (repeatable)",
    )
    ap.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()
    settings = get_settings()
    outputs = args.outputs or settings.outputs_root or settings.outputs_dir
    cache = args.cache or (outputs / "_cache")
    protected = cited_keys(outputs)
    found = candidates(cache, args.crawl, protected)
    by, files = Counter(), Counter()
    for _, size, why in found:
        by[why] += size
        files[why] += 1
    total = sum(by.values())
    print(
        f"{'DRY RUN' if not args.apply else 'APPLY'}: cache {cache}; {len(protected)} cited addresses are protected"
    )
    for why, n in by.most_common():
        print(f"  would remove {files[why]:5} files, {mb(n):>10}   {why}")
    print(f"  TOTAL        {sum(files.values()):5} files, {mb(total):>10}")
    if not args.apply:
        print("Nothing was deleted. Run with --apply --yes to delete.")
        return
    if not args.yes:
        raise SystemExit("--apply needs --yes")
    for f, _, _ in found:
        f.unlink(missing_ok=True)
    print("Deleted.")


if __name__ == "__main__":
    main()
