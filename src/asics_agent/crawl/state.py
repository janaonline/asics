"""The crawl state of one agency: a small SQLite file, so a crawl can stop and resume.

One row per page or document the crawl knows (queued, read, failed ...), plus a few key/value facts
(the home page, the hosts, the run statistics). The file lives in the city's folder
(`<workspace>/crawl/<parastatal id>.db`), next to the Sources workbook it describes. The Site Pages sheet
and the completeness flag are both rendered from it. All writes come from one thread (the crawler's
main loop); the workers only fetch.
"""

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

# status values
QUEUED = "queued"
DONE = "done"  # read: text saved
FAILED = "failed"  # could not be opened (the reason is in `fail`)
SCAN = "scan"  # a scanned PDF: not read, "needs human read" (the site crawl never sends scans for model reading)
UNSUPPORTED = "unsupported"  # old Excel/Word, archives ...: recorded, "not read: needs human read"
GATED = "gated"  # a captcha or login page stands in front of it: a person must open it
THIN = "thin"  # opened, but under the readable-text minimum (an index or image page)
ARCHIVED = "archived"  # only an archived (or stale) copy exists: never completes a crawl
SKIPPED = "skipped"  # not fetched: robots.txt, a cap, the host's request cap

COLUMNS = (
    "key", "url", "host", "depth", "parent", "anchor", "in_menu", "phase", "kind", "link_types",
    "rel", "status", "fail", "detail", "title", "words", "fmt", "machine_readable", "copy_type",
    "content_path", "snapshot_path", "final_url", "page_types", "topic", "attempts", "seq",
    "pub_date", "upload_date", "period", "retrieved", "non_english", "via", "tags", "tag_source", "seconds", "stages", "parent_types", "seed",
    "decision_score", "decision_raw", "decision_target", "decision_reason", "promoted_rank", "promotion",
    "pager", "pager_root", "pager_open", "pager_cut",
)  # fmt: skip

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
  key TEXT PRIMARY KEY, url TEXT, host TEXT, depth INTEGER, parent TEXT, anchor TEXT,
  in_menu INTEGER DEFAULT 0, phase INTEGER DEFAULT 1, kind TEXT DEFAULT 'page',
  link_types TEXT DEFAULT '', rel REAL DEFAULT 0, status TEXT DEFAULT 'queued', fail TEXT DEFAULT '',
  detail TEXT DEFAULT '', title TEXT DEFAULT '', words INTEGER DEFAULT 0, fmt TEXT DEFAULT 'HTML',
  machine_readable TEXT DEFAULT '', copy_type TEXT DEFAULT '', content_path TEXT DEFAULT '',
  snapshot_path TEXT DEFAULT '', final_url TEXT DEFAULT '', page_types TEXT DEFAULT '',
  topic INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, seq INTEGER DEFAULT 0,
  pub_date TEXT DEFAULT '', upload_date TEXT DEFAULT '', period TEXT DEFAULT '',
  retrieved TEXT DEFAULT '', non_english INTEGER DEFAULT 0, via TEXT DEFAULT '',
  tags TEXT DEFAULT '', tag_source TEXT DEFAULT '', seconds REAL DEFAULT 0, stages TEXT DEFAULT '',
  parent_types TEXT DEFAULT '', seed TEXT DEFAULT '',
  decision_score REAL DEFAULT 0, decision_raw REAL DEFAULT 0, decision_target TEXT DEFAULT '',
  decision_reason TEXT DEFAULT '', promoted_rank INTEGER DEFAULT 0, promotion TEXT DEFAULT '',
  pager TEXT DEFAULT '', pager_root TEXT DEFAULT '', pager_open INTEGER DEFAULT 0, pager_cut INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pages_status ON pages(status);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS decisions (
  key TEXT PRIMARY KEY, status TEXT DEFAULT '', detail TEXT DEFAULT '', answers TEXT DEFAULT '{}',
  best_code TEXT DEFAULT '', best_p REAL DEFAULT 0, passing INTEGER DEFAULT 0, kept INTEGER DEFAULT 0,
  kept_codes TEXT DEFAULT '', keep_note TEXT DEFAULT '', cut INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0,
  usd REAL DEFAULT 0, cache_key TEXT DEFAULT '', from_cache INTEGER DEFAULT 0, model TEXT DEFAULT ''
);
"""


@dataclass
class Page:
    key: str
    url: str
    host: str = ""
    depth: int = 0
    parent: str = ""
    anchor: str = ""
    in_menu: int = 0
    phase: int = 1
    kind: str = "page"
    link_types: str = ""
    rel: float = 0.0
    status: str = QUEUED
    fail: str = ""
    detail: str = ""
    title: str = ""
    words: int = 0
    fmt: str = "HTML"
    machine_readable: str = ""
    copy_type: str = ""
    content_path: str = ""
    snapshot_path: str = ""
    final_url: str = ""
    page_types: str = ""
    topic: int = 0
    attempts: int = 0
    seq: int = 0
    pub_date: str = ""
    upload_date: str = ""
    period: str = ""
    retrieved: str = ""
    non_english: int = 0
    via: str = ""
    tags: str = ""  # question IDs the page could answer (crawl/tagger.py)
    tag_source: str = ""
    seconds: float = 0.0  # time spent fetching it, retries and fallbacks included
    stages: str = ""  # what each stage of the fetch chain did
    parent_types: str = ""  # the page types of the page that linked to it
    seed: str = ""  # how the page was first found: "" (a link), "sitemap", "robots", "menu", "search"
    # The link decision hook (crawl/decide.py), recorded when the link was queued. decision_score includes the
    # repeat penalty (queue order); decision_raw is the same link scored with nothing taken yet; a score below 0 is
    # a never-fetch link; decision_target "" = no target matched.
    decision_score: float = 0.0
    decision_raw: float = 0.0
    decision_target: str = ""
    decision_reason: str = ""
    # Promotion to the Citation Sheet (crawl/promote.py): the rank when promoted (0 = not), and the outcome text
    promoted_rank: int = 0
    promotion: str = ""
    # Pagination (crawl/pages.py find_pagers): the kinds of pager the page's HTML showed ("next", "numbered",
    # "load-more", "view-all-js", "client-side"); pager_root = the key of the first page of the list when this
    # page was reached along a pager chain ("" for any other page); pager_open = 1 when something seen was not
    # (or could not be) followed; pager_cut = pager links left out by the per-list or per-agency cap.
    pager: str = ""
    pager_root: str = ""
    pager_open: int = 0
    pager_cut: int = 0

    @property
    def types(self) -> list[str]:
        return [t for t in self.page_types.split(",") if t]


class CrawlState:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            have = {r[1] for r in self._db.execute("PRAGMA table_info(pages)")}
            for column, ddl in (
                ("seconds", "REAL DEFAULT 0"),
                ("stages", "TEXT DEFAULT ''"),
                ("parent_types", "TEXT DEFAULT ''"),
                ("seed", "TEXT DEFAULT ''"),
                ("decision_score", "REAL DEFAULT 0"),
                ("decision_raw", "REAL DEFAULT 0"),
                ("decision_target", "TEXT DEFAULT ''"),
                ("decision_reason", "TEXT DEFAULT ''"),
                ("promoted_rank", "INTEGER DEFAULT 0"),
                ("promotion", "TEXT DEFAULT ''"),
                ("pager", "TEXT DEFAULT ''"),
                ("pager_root", "TEXT DEFAULT ''"),
                ("pager_open", "INTEGER DEFAULT 0"),
                ("pager_cut", "INTEGER DEFAULT 0"),
            ):  # a state file written by an earlier version gets the new columns
                if column not in have:
                    self._db.execute(f"ALTER TABLE pages ADD COLUMN {column} {ddl}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- meta ---------------------------------------------------------------------------------------
    def get(self, key: str, default=None):
        with self._lock:
            row = self._db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["v"])
        except ValueError:
            return default

    def set(self, key: str, value) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (key, json.dumps(value)),
            )
            self._db.commit()

    # -- pages --------------------------------------------------------------------------------------
    def has(self, key: str) -> bool:
        with self._lock:
            return (
                self._db.execute("SELECT 1 FROM pages WHERE key=?", (key,)).fetchone() is not None
            )

    def add(self, page: Page) -> bool:
        """Queue a page; False when its key is already known (the first sighting keeps its depth)."""
        values = [getattr(page, c) for c in COLUMNS]
        with self._lock:
            cur = self._db.execute(
                f"INSERT OR IGNORE INTO pages({','.join(COLUMNS)}) VALUES({','.join('?' * len(COLUMNS))})",
                values,
            )
            self._db.commit()
            return cur.rowcount == 1

    def update(self, key: str, **fields) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self._db.execute(f"UPDATE pages SET {sets} WHERE key=?", [*fields.values(), key])
            self._db.commit()

    def page(self, key: str) -> Page | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM pages WHERE key=?", (key,)).fetchone()
        return Page(**dict(row)) if row else None

    def pages(self, where: str = "", args: tuple = (), order: str = "seq, key") -> list[Page]:
        sql = "SELECT * FROM pages" + (f" WHERE {where}" if where else "") + f" ORDER BY {order}"
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [Page(**dict(r)) for r in rows]

    def count(self, where: str = "", args: tuple = ()) -> int:
        sql = "SELECT COUNT(*) FROM pages" + (f" WHERE {where}" if where else "")
        with self._lock:
            return self._db.execute(sql, args).fetchone()[0]

    # -- decisions (crawl/page_decisions.py): one row per page the decision tool looked at ----------------------
    DECISION_FIELDS = ("status", "detail", "answers", "best_code", "best_p", "passing", "kept", "kept_codes", "keep_note",
                       "cut", "tokens", "usd", "cache_key", "from_cache", "model")  # fmt: skip

    def save_decision(self, key: str, **fields) -> None:
        bad = set(fields) - set(self.DECISION_FIELDS)
        if bad:
            raise ValueError(f"unknown decision field(s): {sorted(bad)}")
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO decisions (key) VALUES (?)", (key,))
            if fields:
                sets = ", ".join(f"{c}=?" for c in fields)
                self._db.execute(f"UPDATE decisions SET {sets} WHERE key=?", [*fields.values(), key])
            self._db.commit()

    def decision(self, key: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM decisions WHERE key=?", (key,)).fetchone()
        return dict(row) if row else None

    def decisions(self) -> dict[str, dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM decisions").fetchall()
        return {r["key"]: dict(r) for r in rows}

    def next_seq(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM pages").fetchone()
        return row[0] + 1

    def next_queued(self, limit: int, phase: int | None = None, kinds: tuple[str, ...] | None = None) -> list[Page]:
        """The best queued pages: lowest phase, then highest relevance, then shallowest, then first seen.
        `kinds` (None = every kind) limits the answer to these kinds ("page", "doc"): used when one cap is full."""
        where = "status=?"
        args: list = [QUEUED]
        if phase is not None:
            where += " AND phase=?"
            args.append(phase)
        if kinds is not None:
            where += f" AND kind IN ({','.join('?' * len(kinds))})"
            args.extend(kinds)
        sql = f"SELECT * FROM pages WHERE {where} ORDER BY phase, rel DESC, depth, rowid LIMIT ?"
        with self._lock:
            rows = self._db.execute(sql, [*args, limit]).fetchall()
        return [Page(**dict(r)) for r in rows]
