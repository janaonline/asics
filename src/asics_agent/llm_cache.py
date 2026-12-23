"""Saved Claude answers, one small JSON file per exact input, inside the run's own folder (`run_state/llm/`).

Why: a retry in the same folder after a crash must not pay twice for an answer it already has.

The key is a hash of everything that decides the answer: the agent and its exact system prompt (agent file, shared rules,
skills), the model, the effort, the tool list and web limits, the whole user text (it holds the page text and the team memory
notes), the URLs the tools may return, the reply schema and the tool-call limit. Change any one and the key changes.

Which agents:
  * no tools (the source assessor: its input is the page text): cached whenever the folder has a cache, for 14 days;
  * agents with web tools (finder, profiler, citation builder): the live web may have changed, so they are cached ONLY when the
    run is a resume (RunOptions.resume), for 3 days;
  * `RunOptions.no_llm_cache` switches everything off.
A failed or refused call is never saved. Nothing here is shared between cities or folders.
"""

import hashlib
import json
import time
from pathlib import Path

TTL_NO_TOOLS = 14 * 86400
TTL_WITH_TOOLS = 3 * 86400
STATS = {"hits": 0, "stored": 0}


def enabled(options, *, has_tools: bool) -> bool:
    if getattr(options, "no_llm_cache", False):
        return False
    return bool(getattr(options, "resume", False)) if has_tools else True


def make_key(**parts) -> str:
    blob = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


class LlmCache:
    def __init__(self, folder, ttl: float):
        self.folder, self.ttl = Path(folder), ttl

    def _file(self, key: str) -> Path:
        return self.folder / f"{key}.json"

    def get(self, key: str) -> dict | None:
        f = self._file(key)
        try:
            if time.time() - f.stat().st_mtime > self.ttl:
                return None
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(data, dict) and "reply" in data:
            STATS["hits"] += 1
            return data
        return None

    def put(self, key: str, *, reply: dict, urls, notes, pages) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self._file(key).with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"reply": reply, "urls": sorted(urls), "notes": list(notes), "pages": [list(p) for p in pages or []]}, ensure_ascii=False, default=str),
                encoding="utf-8",
            )
            tmp.replace(self._file(key))
            STATS["stored"] += 1
        except Exception:  # never stop a paid call over a cache write
            import logging

            logging.exception("could not save an answer to the cache")
