"""A persistent local search index over every cached page and document: BM25 ranking, per agency and per
State. No model call, no network.

Storage is one SQLite file with an FTS5 table (`outputs/_cache/index/index.db`, git-ignored with the rest of
`outputs/_cache/`). SQLite's FTS5 `bm25()` ranks the passages. `SearchIndex` is the interface: a later
backend (embeddings) implements the same `add`, `search` and `rebuild`, and the callers do not change.

An agency is identified by (city, State, agency): the same agency code can exist in two cities (both Bengaluru
and Bhubaneswar have a "BDA"), so a search always names the city or the State, and a document is replaced only
inside its own (city, State, agency). Every passage records where it came from (`origin`):
  own_site           a page of the agency's own site (its home host and its own hosts)
  official_external  a page of another official site (a government or public-sector host)
  citation_sheet     a copy kept for a Citation Sheet row that is on neither
A search used for an absence decision filters to `origin="own_site"`.

A document is split into passages of about `PASSAGE_WORDS` words. A passage knows its location: "page N" for
a PDF (the `[page N]` markers the text extractor writes), or "part N" for a web page. `search` returns
passages with the document's URL and its copy mark, so a caller can show exactly what a hit rests on.
"""

import re
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

PASSAGE_WORDS = 120
OWN_SITE, OFFICIAL_EXTERNAL, CITATION_SHEET = "own_site", "official_external", "citation_sheet"
ORIGINS = (OWN_SITE, OFFICIAL_EXTERNAL, CITATION_SHEET)
_OFFICIAL_HOST = re.compile(r"(?:^|\.)(?:gov\.in|nic\.in|gov\.uk|gov)$|\.gov\.[a-z]{2}$", re.I)


def origin_of(url: str, own_hosts) -> str:
    """own_site when the address is on one of the agency's own hosts, official_external for another government
    host, else citation_sheet."""
    from urllib.parse import urlsplit

    host = (urlsplit(url).netloc or "").lower().removeprefix("www.")
    if any(host == h or host.endswith("." + h) for h in own_hosts if h):
        return OWN_SITE
    return OFFICIAL_EXTERNAL if _OFFICIAL_HOST.search(host) else CITATION_SHEET


_PAGE = re.compile(r"(?m)^\[page (\d+)\]\s*$")


@dataclass
class Document:
    url: str
    text: str
    agency: str = ""
    state: str = ""
    title: str = ""
    copy_type: str = ""
    city: str = ""
    origin: str = ""


@dataclass
class Passage:
    url: str
    title: str
    copy_type: str
    location: str
    text: str
    score: float
    agency: str = ""
    state: str = ""
    city: str = ""
    origin: str = ""


class SearchIndex(Protocol):
    def add(self, doc: Document) -> int: ...
    def search(
        self,
        terms: str,
        *,
        agency: str = "",
        state: str = "",
        city: str = "",
        origin: str = "",
        limit: int = 10,
    ) -> list[Passage]: ...
    def rebuild(self, docs: Iterable[Document]) -> int: ...


def passages_of(text: str) -> list[tuple[str, str]]:
    """[(location, passage text)] for a document: by page when it has [page N] markers, else by part."""
    out: list[tuple[str, str]] = []
    marks = list(_PAGE.finditer(text))
    sections = (
        [(f"page {m.group(1)}", text[m.end() : (marks[i + 1].start() if i + 1 < len(marks) else len(text))]) for i, m in enumerate(marks)]
        if marks
        else [("", text)]
    )  # fmt: skip
    part = 0
    for loc, body in sections:
        words = body.split()
        for i in range(0, len(words), PASSAGE_WORDS):
            chunk = " ".join(words[i : i + PASSAGE_WORDS])
            if not chunk:
                continue
            part += 1
            out.append((loc or f"part {part}", chunk))
    return out


def _query(terms: str) -> str:
    """An FTS5 query from plain words: every word quoted, joined with OR (BM25 ranks the passages that
    match most of them first)."""
    words = re.findall(r"\w+", terms.lower())
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


class FtsIndex:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock:
            cols = [r[1] for r in self._db.execute("PRAGMA table_info(passages)")]
            if cols and "origin" not in cols:  # an index of the first version: a cache, rebuilt
                self._db.execute("DROP TABLE passages")
            self._db.executescript(
                "CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5("
                "text, url UNINDEXED, title UNINDEXED, copy_type UNINDEXED, location UNINDEXED, "
                "agency UNINDEXED, state UNINDEXED, city UNINDEXED, origin UNINDEXED, tokenize='unicode61');"
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add(self, doc: Document) -> int:
        """Index (or re-index) one document; returns its number of passages."""
        rows = [
            (
                text,
                doc.url,
                doc.title,
                doc.copy_type,
                loc,
                doc.agency,
                doc.state,
                doc.city,
                doc.origin,
            )
            for loc, text in passages_of(doc.text)
        ]
        with self._lock:
            self._db.execute(
                "DELETE FROM passages WHERE url=? AND agency=? AND state=? AND city=?",
                (doc.url, doc.agency, doc.state, doc.city),
            )
            self._db.executemany("INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?)", rows)
            self._db.commit()
        return len(rows)

    def search(
        self,
        terms: str,
        *,
        agency: str = "",
        state: str = "",
        city: str = "",
        origin: str = "",
        limit: int = 10,
    ) -> list[Passage]:
        """The best passages. `agency` alone is ambiguous across cities: give `city` or `state` as well. `origin`
        ("own_site", "official_external", "citation_sheet") keeps one kind of source: an absence decision
        uses own_site."""
        q = _query(terms)
        if not q:
            return []
        where, args = "passages MATCH ?", [q]
        if agency:
            where += " AND agency = ?"
            args.append(agency)
        if state:
            where += " AND state = ?"
            args.append(state)
        if city:
            where += " AND city = ?"
            args.append(city)
        if origin:
            where += " AND origin = ?"
            args.append(origin)
        sql = (
            "SELECT text, url, title, copy_type, location, agency, state, bm25(passages), city, origin "
            f"FROM passages WHERE {where} ORDER BY bm25(passages) LIMIT ?"
        )
        with self._lock:
            rows = self._db.execute(sql, [*args, limit]).fetchall()
        # bm25() is lower for a better match; return a positive score, larger is better
        return [
            Passage(r[1], r[2], r[3], r[4], r[0], round(-r[7], 4), r[5], r[6], r[8], r[9])
            for r in rows
        ]

    def rebuild(self, docs: Iterable[Document]) -> int:
        """Drop everything and index `docs`; returns the number of passages."""
        with self._lock:
            self._db.execute("DELETE FROM passages")
            self._db.commit()
        return sum(self.add(d) for d in docs)

    def stats(self) -> dict:
        with self._lock:
            n, urls, agencies = self._db.execute(
                "SELECT COUNT(*), COUNT(DISTINCT url), COUNT(DISTINCT city || '/' || state || '/' || agency) FROM passages"
            ).fetchone()
            by_origin = dict(
                self._db.execute("SELECT origin, COUNT(*) FROM passages GROUP BY origin").fetchall()
            )
        return {"passages": n, "documents": urls, "agencies": agencies, "by_origin": by_origin}


def index_path(outputs_root: Path | str) -> Path:
    return Path(outputs_root) / "_cache" / "index" / "index.db"


def open_index(outputs_root: Path | str) -> FtsIndex:
    return FtsIndex(index_path(outputs_root))


def search(
    agency: str,
    terms: str,
    *,
    outputs_root: Path | str,
    state: str = "",
    city: str = "",
    origin: str = "",
    limit: int = 10,
) -> list[Passage]:
    """The passages of an agency's cached pages and documents that best match `terms`. Name the city or the
    State: an agency code alone can mean two agencies."""
    idx = open_index(outputs_root)
    try:
        return idx.search(terms, agency=agency, state=state, city=city, origin=origin, limit=limit)
    finally:
        idx.close()


def documents_from_crawl(
    db, agency: str, state_name: str = "", city: str = ""
) -> Iterable[Document]:
    """The pages a crawl read, with their saved text. A page on one of the crawl's own hosts is own_site."""
    from asics_agent.crawl.crawler import _read_text
    from asics_agent.crawl.state import DONE

    own = set(db.get("hosts", []) or [])
    for p in db.pages("status=?", (DONE,)):
        text = _read_text(p.content_path) if p.content_path else ""
        if text.strip():
            yield Document(
                p.url, text, agency, state_name, p.title, p.copy_type, city, origin_of(p.url, own)
            )
