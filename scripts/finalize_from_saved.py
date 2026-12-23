"""Build a city's Sources workbook from the work a stopped Step 1 run saved. FREE: no model, no fetch, no paid call.

    uv run python scripts/finalize_from_saved.py <folder> [<folder> ...] [--force]
    uv run python scripts/finalize_from_saved.py --all-cities <root>          # every city folder with saved work under <root>

<folder> is a city folder (it holds run_state/) or a run folder that holds cities (outputs/_eval_runs/<run>/).
It reads <city folder>/run_state/ (final_input.json, else pre_final.json, else the per-step files) and writes the city's
Sources workbook, links.db and sources_summary.json with the same code a normal run uses. An existing workbook is copied to
history/ first; one that is newer than the saved work is left alone unless you pass --force.
Scanned PDFs are not read in a build from work saved before that step (marked "needs human read").
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent import step1_output  # noqa: E402


def city_folders(path: Path) -> list[Path]:
    if (path / "run_state").is_dir():
        return [path]
    return sorted(p.parent for p in path.glob("**/cities/*/run_state") if p.is_dir())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*", type=Path)
    ap.add_argument("--all-cities", type=Path, metavar="ROOT")
    ap.add_argument("--force", action="store_true", help="replace a workbook that is newer than the saved work")
    args = ap.parse_args()
    targets = []
    for f in [*args.folders, *([args.all_cities] if args.all_cities else [])]:
        targets += city_folders(f)
    if not targets:
        print("No folder with a run_state/ was found.")
        return 2
    failed = 0
    print(f"{'City folder':60} | Result")
    for t in targets:
        try:
            r = step1_output.build_from_saved(t, force=args.force)
            note = f"built {r['path'].name} from {r['stage']} ({r['agencies']} agency files)" + ("" if r["scans_read"] else "; scans not read")
            if r["problems"]:
                note += "; side files with problems: " + "; ".join(r["problems"])
            print(f"{str(t)[-60:]:60} | {note}")
        except Exception as exc:
            failed += 1
            print(f"{str(t)[-60:]:60} | NOT built: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
