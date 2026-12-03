"""Save the decisions typed into a Review Queue sheet as golden data.

    uv run python scripts/import_reviews.py path/to/ASICS_Parastatal_Bengaluru_Phase2.xlsx [more workbooks ...]
    uv run python scripts/import_reviews.py --latest            # the newest Step 2 answers workbook of every city

Reads the Review Queue sheet of each workbook (Step 2 answers or Compare), takes every row whose Reviewer
Decision is Agree, Change or Disagree, and appends it to outputs/reviews/reviews.jsonl with the FINAL score
(the draft score for Agree, the Reviewer Score otherwise). A decision already in the file is not added twice.
scripts/eval_report.py reads that file as golden data. No model call, no web access; no workbook is changed.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent import review_queue, reviews  # noqa: E402
from asics_agent.categories import category_settings  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.workbook import answers_files  # noqa: E402


def latest_answers(settings) -> list[Path]:
    out = []
    cities = settings.outputs_dir / "cities"
    for folder in sorted(cities.glob("*")) if cities.exists() else []:
        files = sorted(answers_files(folder, settings), key=lambda p: p.stat().st_mtime)
        if files:
            out.append(files[-1])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("workbooks", nargs="*", type=Path)
    ap.add_argument(
        "--latest", action="store_true", help="the newest Step 2 answers workbook of every city"
    )
    ap.add_argument("--category", default="parastatal")
    args = ap.parse_args(argv)
    settings = category_settings(get_settings(), args.category)
    paths = list(args.workbooks) + (latest_answers(settings) if args.latest else [])
    if not paths:
        ap.error("give a workbook, or --latest")
    root = settings.outputs_root or settings.outputs_dir
    total = 0
    for path in paths:
        queue = reviews.read_queue(path)
        result = reviews.import_decisions(root, queue, category=settings.category, source=path.name)
        total += result.added + result.replaced
        decided = [r for r in queue if r["decision"]]
        print(
            f"{path.name}: {len(decided)} decided row(s), {result.added} new, {result.replaced} replaced, "
            f"{result.unchanged} already saved"
        )
        for r in decided:
            if r["final_score"] is None:
                print(
                    f"  note: {r['parastatal']} {r['question']} is {r['label']}: not a final score yet"
                )
    print(
        f"{total} decision(s) saved in {review_queue.reviews_path(root)} (earlier file kept in reviews/history/)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
