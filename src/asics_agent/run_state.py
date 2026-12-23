"""Crash-safe saving for Step 1: what the run has found is written to the city's `run_state/` folder as plain JSON as it goes,
so a crash in a late step (the workbook writer, a bad cell) never throws away the paid work.

    <city folder>/run_state/
        run.json              the run's settings that matter for reuse (category, options, bank hash)
        review.json           the review result: the parastatal list with every tick and website choice
        agency_<ID>.json      one agency's Source rows, issues and tool URLs, written when its research ends
        shared_laws.json      the shared-law rows
        pre_final.json        everything the end step has, before scans are read, the website rule and the final checks
        final_input.json      everything the workbook writer needs, written just before it runs
        llm/<hash>.json       saved Claude answers (llm_cache.py)

Every write goes to a temporary file first and is then renamed, so a crash never leaves a half-written file. Nothing here is
read unless the run is a resume (RunOptions.resume) or `scripts/finalize_from_saved.py` is used. No model, no network.
"""

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from asics_agent.cell_text import clean_text

SCHEMA = 1
FOLDER = "run_state"


def folder_of(workspace) -> Path:
    return Path(workspace) / FOLDER


def llm_dir(run) -> Path:
    """Where this run's saved Claude answers live (llm_cache.py)."""
    return folder_of(run.workspace) / "llm"


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text)) or "x"


def _clean(obj):
    """Strings without lone surrogates (they cannot be written as UTF-8)."""
    if isinstance(obj, str):
        return clean_text(obj)
    if isinstance(obj, dict):
        return {_clean(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_clean(v) for v in obj]
    return obj


class RunState:
    def __init__(self, workspace):
        self.dir = folder_of(workspace)

    # -- files ---------------------------------------------------------------------------------------------------------
    def path(self, name: str) -> Path:
        return self.dir / f"{name}.json"

    def write(self, name: str, payload: dict) -> Path:
        """Atomic: the whole file or nothing. Never raises for a save problem: a failed save must not stop a paid run."""
        target = self.path(name)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            data = {"schema": SCHEMA, "saved_at": datetime.now().isoformat(timespec="seconds"), **payload}
            tmp = target.with_suffix(f".tmp{os.getpid()}")
            tmp.write_text(json.dumps(_clean(data), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            tmp.replace(target)
        except Exception:  # a save problem is logged, never fatal
            import logging

            logging.exception("could not save run_state/%s", name)
        return target

    def read(self, name: str) -> dict | None:
        try:
            data = json.loads(self.path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("schema") == SCHEMA else None

    def agency_files(self) -> list[Path]:
        return sorted(self.dir.glob("agency_*.json")) if self.dir.exists() else []

    def exists(self) -> bool:
        return self.dir.exists() and any(self.dir.glob("*.json"))


# -- model <-> JSON ---------------------------------------------------------------------------------------------------------
def dump(models) -> list[dict]:
    return [m.model_dump(mode="json") for m in models]


def load_sources(rows):
    from asics_agent.models import Source

    return [Source.model_validate(r) for r in rows or []]


def load_issues(rows):
    from asics_agent.models import Issue

    return [Issue.model_validate(r) for r in rows or []]


def load_parastatals(rows):
    from asics_agent.models import Parastatal

    return [Parastatal.model_validate(r) for r in rows or []]


# -- when a saved agency may be reused ----------------------------------------------------------------------------------------
def agency_fingerprint(task, settings, options) -> str:
    """A hash of everything that decides what an agency's research finds. A change in any of it means the saved rows are not
    reused. The run id and the time are not part of it."""
    from asics_agent.agent_setup import fingerprint
    from asics_agent.crawl import page_decisions

    p = task["parastatal"]
    qs = task.get("task_questions", [])
    eff = page_decisions.effective(settings)
    parts = {
        "parastatal": p.model_dump(mode="json"),
        "questions": [[q.id, q.text] for q in qs],
        "existing": sorted(s.key for s in task.get("existing", [])),
        "options": {
            k: getattr(options, k, None)
            for k in ("model", "effort", "web_search_max_uses", "max_tool_calls", "full_refresh", "ignore_team_links", "deep_crawl", "site_decisions")
        },
        "settings": {
            "model": settings.model,
            "site_crawl": settings.site_crawl,
            "site_decisions": eff.site_decisions,
            "site_decisions_header": getattr(settings, "site_decisions_header", False),
            "site_decisions_p_min": getattr(settings, "site_decisions_p_min", None),
            "required_sources": settings.required_sources,
        },
        "agent_setup": fingerprint(settings.agent_setup_dir),
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def save_agency(task, settings, options, *, sources, issues, tool_urls) -> None:
    run = task["run"]
    p = task["parastatal"]
    RunState(run.workspace).write(
        f"agency_{safe_name(p.id)}",
        {
            "parastatal_id": p.id,
            "fingerprint": agency_fingerprint(task, settings, options),
            "sources": dump(sources),
            "issues": dump(issues),
            "tool_urls": sorted(tool_urls),
        },
    )


def saved_agency(task, settings, options) -> dict | None:
    """The saved result of this agency when the run is a resume and nothing that matters has changed, else None."""
    if not getattr(options, "resume", False):
        return None
    saved = RunState(task["run"].workspace).read(f"agency_{safe_name(task['parastatal'].id)}")
    if not saved or saved.get("fingerprint") != agency_fingerprint(task, settings, options):
        return None
    return {"sources": load_sources(saved["sources"]), "issues": load_issues(saved["issues"]), "tool_urls": list(saved.get("tool_urls", []))}
