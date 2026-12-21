"""Model-led link choosing, offline: the model reads a saved link map and says which pages it would open per question.

This is the MODEL SIDE of the replay. It knows the links of a site (the full link map when there is one, else the
saved crawl database), the questions (text, methodology, evidence, check) and a model. It knows NOTHING about the
links the team cited: this module imports no evaluation code, and `scripts/model_link_replay.py` hands the scorer
(src/asics_agent/eval_link_replay.py) only the picks it made. tests/test_link_replay.py checks both.

Two steps per agency, as in the plan:
  (a) decode and group: the model reads every link (address, anchor, depth, language, menu flag) and gives named
      groups, plus an English gloss of every non-English anchor. One call per chunk of links.
  (b) choose: for each question, with the grouped map in the prompt, the model returns the ids of the pages it would
      open, best first. Only ids that exist are kept; anything else is dropped and counted.
No page is fetched here. The status of a link in the old crawl (read, queued) is not shown to the model.
"""

import json
import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from asics_agent.crawl.pages import language_of
from asics_agent.gemini import BudgetExceeded, GeminiError

CHUNK = 900  # links per decode call
MAX_PICKS = 10
LINE_PATH, LINE_ANCHOR = 90, 60  # characters kept of an address path and an anchor in a prompt line
HARD_STOP_USD = 2.0  # a replay run never spends more than this


@dataclass
class LinkRow:
    id: int
    url: str
    anchor: str = ""
    depth: int = 0
    parent: str = ""
    in_menu: bool = False
    language: str = ""
    non_english: bool = False
    status: str = ""  # of the old crawl; NEVER put in a prompt
    kind: str = "page"

    @property
    def is_non_english(self) -> bool:
        return self.non_english or self.language not in ("", "english")


@dataclass
class SiteLinks:
    agency: str
    source: str  # "map" or "crawl db"
    links: list[LinkRow]
    path: str = ""
    note: str = ""


def _folder(run_dir: Path | str, city: str | None) -> Path:
    root = Path(run_dir) / "Parastatal" / "cities"
    dirs = sorted(p for p in root.iterdir() if p.is_dir())
    if city:
        dirs = [d for d in dirs if d.name.lower() == city.lower()]
    if len(dirs) != 1:
        raise ValueError(f"expected one city folder in {root}, found {[d.name for d in dirs]}; give --city")
    return dirs[0]


def load_links(run_dir: Path | str, agency: str, city: str | None = None, source: str = "auto") -> SiteLinks:
    """The links of one agency: the full map (crawl/<id>.map.json) when it exists, else the saved crawl database
    (crawl/<id>.db, opened read only). `source` "map" or "db" forces one."""
    folder = _folder(run_dir, city)
    mp, db = folder / "crawl" / f"{agency}.map.json", folder / "crawl" / f"{agency}.db"
    if source in ("auto", "map") and mp.exists():
        doc = json.loads(mp.read_text(encoding="utf-8"))
        rows = [
            LinkRow(
                i, r["url"], r.get("anchor", ""), int(r.get("depth", 0)), r.get("parent", ""), bool(r.get("in_menu")),
                r.get("language") or language_of(r.get("anchor", "")), bool(r.get("non_english")),
                r.get("status", ""), r.get("kind", "page"),
            )
            for i, r in enumerate(doc["links"])
        ]  # fmt: skip
        note = f"stop: {doc.get('stop_reason')}; complete: {doc.get('complete')}"
        return SiteLinks(agency, "map", rows, str(mp), note)
    if source == "map":
        raise FileNotFoundError(f"no link map at {mp}")
    if not db.exists():
        raise FileNotFoundError(f"no link map and no crawl database for {agency} in {folder / 'crawl'}")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        got = con.execute(
            "SELECT url, anchor, depth, parent, in_menu, status, kind, non_english FROM pages ORDER BY seq, key"
        ).fetchall()
    finally:
        con.close()
    rows = [
        LinkRow(i, u, a or "", int(d or 0), p or "", bool(m), language_of(a or "") if d else "", bool(n), s, k or "page")
        for i, (u, a, d, p, m, s, k, n) in enumerate(got)
    ]  # fmt: skip
    return SiteLinks(agency, "crawl db", rows, str(db), "the saved crawl database (links the old crawl met)")


# -- prompts (no evaluation data goes in here) -------------------------------------------------------------------
def short_url(url: str) -> str:
    p = urlsplit(url)
    return ((p.path or "/") + (f"?{p.query}" if p.query else ""))[:LINE_PATH]


def line_of(row: LinkRow, gloss: str = "") -> str:
    anchor = re.sub(r"\s+", " ", row.anchor or "").strip()[:LINE_ANCHOR]
    extra = f" ({gloss})" if gloss else ""
    return f"{row.id}|d{row.depth}|{'M' if row.in_menu else '-'}|{short_url(row.url)}|{anchor}{extra}"


DECODE_SYSTEM = (
    "You help a research team understand the site map of an Indian government agency's website. The links may be in "
    "English, Kannada, Hindi, Odia or other languages. Answer with JSON only."
)


def decode_prompt(rows: list[LinkRow]) -> str:
    lines = "\n".join(line_of(r) for r in rows)
    return (
        "Each line is one link: id|depth|M if it is in a menu|address path|link text.\n"
        "Group ALL the links into 8 to 25 named groups by what the pages are about (for example: Right to Information; "
        "Budget and finance; Acts and rules; Board and officers; Tenders; Services; News; Documents library; Other). "
        "Every id must be in exactly one group. For every link whose text is not English, give a short English "
        "meaning in `glosses`.\n"
        'Return JSON: {"groups": [{"name": str, "about": str (English, one line), "ids": [int]}], '
        '"glosses": {"<id>": "English meaning"}}\n\nLINKS:\n' + lines
    )


@dataclass
class Decoded:
    groups: dict = field(default_factory=dict)  # name -> {"about": str, "ids": [int]}
    glosses: dict = field(default_factory=dict)  # id -> English meaning


def merge_decoded(parts: list[dict], rows: list[LinkRow]) -> Decoded:
    valid = {r.id for r in rows}
    out, placed = Decoded(), set()
    for part in parts:
        for g in part.get("groups") or []:
            name = str(g.get("name") or "Other").strip() or "Other"
            slot = out.groups.setdefault(name.lower(), {"name": name, "about": str(g.get("about") or ""), "ids": []})
            for i in g.get("ids") or []:
                if isinstance(i, int) and i in valid and i not in placed:
                    slot["ids"].append(i)
                    placed.add(i)
        for k, v in (part.get("glosses") or {}).items():
            if str(k).isdigit() and int(k) in valid:
                out.glosses[int(k)] = str(v)[:80]
    rest = sorted(valid - placed)
    if rest:
        out.groups.setdefault("other", {"name": "Other", "about": "not grouped by the model", "ids": []})["ids"] += rest
    return out


PICK_SYSTEM = (
    "You are an expert at finding where an Indian government agency publishes the evidence for a transparency "
    "question. You are shown a question, how it is scored, and the agency's site map. Answer with JSON only."
)


def pick_prompt(q, rows: list[LinkRow], decoded: Decoded, max_picks: int = MAX_PICKS) -> str:
    by_id = {r.id: r for r in rows}
    blocks = []
    for g in decoded.groups.values():
        body = "\n".join(line_of(by_id[i], decoded.glosses.get(i, "")) for i in g["ids"] if i in by_id)
        blocks.append(f"## {g['name']} - {g['about']}\n{body}")
    return (
        f"QUESTION {q.code}: {q.text}\n\nMETHODOLOGY (how it is scored): {q.methodology}\n\n"
        f"EVIDENCE REQUIRED: {q.evidence}\n\nDOCUMENT CHECK: {q.check}\n\n"
        "SITE MAP. Lines are id|depth|M if in a menu|address path|link text (English meaning).\n"
        + "\n\n".join(blocks)
        + f"\n\nWhich pages would you open to answer this question? Choose up to {max_picks} links, best first, "
        "only from the ids above. A document (PDF) or a list page that leads to it counts. Choose fewer when fewer "
        'are likely. Return JSON: {"picks": [{"id": int, "why": str (one short sentence)}]}'
    )


# -- running ------------------------------------------------------------------------------------------------------
@dataclass
class AgencyPicks:
    agency: str
    source: str
    links: int
    groups: int = 0
    picks: dict = field(default_factory=dict)  # question code -> [{"id", "url", "why"}]
    dropped_ids: int = 0  # ids the model gave that are not in the map
    skipped_for_budget: list = field(default_factory=list)
    failed: dict = field(default_factory=dict)  # question code -> message
    usd: float = 0.0
    calls: int = 0


def _ask(model, prompt: str, system: str):
    last = None
    for _ in range(2):  # one retry when the answer is not JSON
        reply = model.generate(prompt, system=system)
        try:
            return reply.json()
        except GeminiError as e:
            last = e
    raise last


def estimate_tokens(text: str) -> int:
    return int(len(text) / 3.2)  # rough; Kannada and Odia text costs more per character


def run_agency(model, site: SiteLinks, questions, *, max_picks: int = MAX_PICKS, workers: int = 4,
               progress: Callable[[str], None] = print) -> AgencyPicks:  # fmt: skip
    out = AgencyPicks(site.agency, site.source, len(site.links))
    rows = site.links
    parts = []
    for i in range(0, len(rows), CHUNK):
        parts.append(_ask(model, decode_prompt(rows[i : i + CHUNK]), DECODE_SYSTEM))
    decoded = merge_decoded(parts, rows)
    out.groups = len(decoded.groups)
    progress(f"[{site.agency}] map decoded: {len(rows)} links in {out.groups} groups")
    valid = {r.id: r for r in rows}

    def one(q):
        try:
            data = _ask(model, pick_prompt(q, rows, decoded, max_picks), PICK_SYSTEM)
        except BudgetExceeded:
            return q.code, "budget", None
        except GeminiError as e:
            return q.code, "failed", str(e)
        picks, dropped = [], 0
        for p in (data.get("picks") if isinstance(data, dict) else None) or []:
            i = p.get("id") if isinstance(p, dict) else None
            if isinstance(i, int) and i in valid and i not in {x["id"] for x in picks}:
                picks.append({"id": i, "url": valid[i].url, "why": str(p.get("why") or "")[:160]})
            else:
                dropped += 1
        return q.code, "ok", (picks[:max_picks], dropped)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for code, state, payload in pool.map(one, list(questions)):
            if state == "ok":
                out.picks[code], dropped = payload
                out.dropped_ids += dropped
            elif state == "budget":
                out.skipped_for_budget.append(code)
            else:
                out.failed[code] = payload
    return out


# -- the guard ----------------------------------------------------------------------------------------------------
class LeakError(AssertionError):
    """A prompt held a string it must never hold."""


class GuardedModel:
    """Wraps a model so that every prompt is checked, before it is sent, against `forbidden` strings (opaque to this
    module: the caller gives them; this module never learns what they are). A hit raises LeakError and nothing is sent."""

    def __init__(self, model, forbidden):
        self._model = model
        self._forbidden = [f for f in forbidden if f]

    def generate(self, prompt: str, **kw):
        low = prompt.lower()
        for f in self._forbidden:
            if f.lower() in low:
                raise LeakError("a prompt held a forbidden string; nothing was sent")
        return self._model.generate(prompt, **kw)


def guard_token(url: str) -> str:
    """How an address would look as a field of a prompt line (`|path|`): what the guard looks for."""
    return f"|{short_url(url)}|"


def picks_to_json(picks: dict[str, AgencyPicks]) -> dict:
    from dataclasses import asdict

    return {k: asdict(v) for k, v in picks.items()}


def picks_from_json(data: dict) -> dict[str, AgencyPicks]:
    return {k: AgencyPicks(**v) for k, v in data.items()}
