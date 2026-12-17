"""A clean test run started from the portal: its own folder, outputs/_eval_runs/<city>_<YYYYMMDD-HHMMSS>/.

Free and pure (no model, no network). A clean run is the normal Step 1 run with settings whose outputs point at
that folder, so the usual Parastatal/cities/<city>/ layout, its own _cache, _app (cost records) and START_HERE.xlsx
all live inside it, and nothing in the real outputs folder is read or written. One folder per city.

eval_run.json is written at the start (before anything is researched), so the Eval page can name a run that stopped
half way. A run with eval_run.json and no sources_summary.json is "incomplete" (eval_runs.py).
"""

import dataclasses
import getpass
import json
import re
from datetime import datetime
from pathlib import Path

from asics_agent import run_info

EVAL_RUNS = "_eval_runs"
EVAL_RUN_FILE = "eval_run.json"


def is_eval_path(path: Path, root: Path) -> bool:
    """True when `path` lies in <root>/_eval_runs (the folder real pages and Step 2 never read)."""
    try:
        return Path(path).relative_to(root).parts[:1] == (EVAL_RUNS,)
    except ValueError:
        return False


def find_workbooks(root: Path, patterns) -> list[Path]:
    """Sources and answers workbooks anywhere under `root`, leaving out _eval_runs."""
    found = list(root.glob("**/cities/*/ASICS_*_Sources.xlsx"))
    found += [p for pattern in patterns for p in root.glob(f"**/cities/*/answers/*/{pattern}")]
    return [p for p in found if not is_eval_path(p, root)]


def find_rechecked(root: Path) -> list[Path]:
    return [p for p in root.glob("**/*re-checked*.xlsx") if not is_eval_path(p, root)]


def real_root(settings) -> Path:
    return Path(getattr(settings, "outputs_root", None) or settings.outputs_dir)


def clean_folder(settings, city_name: str, now: datetime) -> Path:
    safe = re.sub(r"[^\w\- ]", "", city_name).strip().lower()  # the name eval_runs.py looks for
    return real_root(settings) / EVAL_RUNS / f"{safe}_{now:%Y%m%d-%H%M%S}"


def clean_settings(settings, folder: Path):
    """The same settings with every output path inside `folder` (Parastatal/ etc. kept as in the real tree)."""
    root = real_root(settings)
    try:
        sub = Path(settings.outputs_dir).relative_to(root)
    except ValueError:
        sub = Path(".")
    return dataclasses.replace(settings, outputs_root=folder, outputs_dir=folder / sub)


def deep_crawl_on(settings, options) -> bool:
    return bool(settings.site_crawl if options.deep_crawl is None else options.deep_crawl)


def write_eval_run(folder: Path, settings, city_name: str, options, now: datetime, who: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / EVAL_RUN_FILE
    path.write_text(
        json.dumps(
            {
                "kind": "clean_test_run",
                "city": city_name,
                "started_at": now.isoformat(timespec="seconds"),
                "answer_mode": run_info.norm_mode(getattr(settings, "answer_mode", "")),
                "ignore_team_links": True,
                "deep_crawl": deep_crawl_on(settings, options),
                "full_refresh": bool(options.full_refresh),
                "requested_by": who or _who(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _who() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "unknown"


def read_eval_run(folder: Path) -> dict:
    try:
        data = json.loads((Path(folder) / EVAL_RUN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def prepare(settings, city_name: str, options, now: datetime | None = None, who: str = ""):
    """Make the folder, write eval_run.json, return (folder, settings for the run)."""
    now = now or datetime.now()
    folder = clean_folder(settings, city_name, now)
    write_eval_run(folder, settings, city_name, options, now, who)
    return folder, clean_settings(settings, folder)


def estimate_settings(settings):
    """Settings whose city folder does not exist, so a cost estimate counts a new city (nothing read from real files)."""
    return dataclasses.replace(settings, outputs_dir=real_root(settings) / EVAL_RUNS / "_not_started")


def combination_text(options) -> str:
    """What a clean test run does with the other Step 1 options (shown on the page)."""
    parts = [
        "**Clean test run:** starts from nothing (the city's real workbook, team rows and saved copies are not read) "
        "and keeps everything in outputs/_eval_runs, with its own cache, so it costs a little more than a repeat run. "
        "The city register's agencies are the starting list; the agency search may add more on the review screen."
    ]
    parts.append(
        "**With the deep crawl:** the menu pass is followed by the deep site crawl of each confirmed website; the "
        "run is recorded as deep crawl yes and the cost message shows its ceiling (up to 40 pages per agency)."
        if options.deep_crawl
        else "**Without the deep crawl:** the menu pass only; recorded as deep crawl no."
    )
    parts.append(
        "**Full refresh:** "
        + (
            "ticked, but it changes nothing here: a clean run has no earlier workbook to keep, so everything is searched."
            if options.full_refresh
            else "not needed: a clean run always searches everything."
        )
    )
    parts.append("**Previous workbook upload:** switched off for a clean run.")
    return "\n\n".join(parts)
