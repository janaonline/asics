"""Draft mode: an answer for every applicable question, with a confidence level and a review queue.

`answer_mode: strict` (the default) keeps the gates as they are: a score of 0 needs the required sources, the
scan and, for a website question, a complete crawl; otherwise the score stays blank. `answer_mode: draft`
turns each of those gates into a CONFIDENCE REDUCER and a flag: the model always proposes its best-supported
score (or 0) and says what is missing, and a person checks the rows marked "Needs confirmation".

The three levels (the words a reviewer sees):

    High                = sure.             A positive score, status Answered, a quote found in the saved copy,
                                            every required source present, no archived or partial-scan copy.
    Medium              = probably.         A positive score with a gap in the above, or a 0 with no evidence
                                            where every required document is present, the own-site search found
                                            no relevant passage and the site crawl is COMPLETE.
    Needs confirmation  = please check.     Partial or doubtful evidence, or a 0 whose support is incomplete.

A 0 is never High. An archived copy or a partial scan never supports a High score or a Medium zero. A person
alone decides what stays blank: reason codes "Left for a person", "Scale mismatch" and "No zero condition".

Nothing here names a city, an agency or a question: the rules read only the requirement register
(data/question_source_requirements.yaml), the category settings and the data of the run.
"""

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

HIGH, MEDIUM, NEEDS = "High", "Medium", "Needs confirmation"
LEVELS = (HIGH, MEDIUM, NEEDS)
# What each level means, in plain words (shown in the workbook).
LABELS = {
    HIGH: "High = sure",
    MEDIUM: "Medium = probably",
    NEEDS: "Needs confirmation = please check",
}
HELP_LINES = [f"{LABELS[level]}." for level in LEVELS]
STRICT, DRAFT = "strict", "draft"
# The detail written next to "Left for a person" when the methodology states no zero condition
# (the eight reason codes of reason_codes.py stay as they are).
NO_ZERO_CONDITION = "No zero condition"
# The model's own words for confidence, read from the CONFIDENCE part of its notes. "Low" is the old word.
_MODEL_LEVEL = {"high": HIGH, "medium": MEDIUM, "low": NEEDS, "needs confirmation": NEEDS}
PASSAGE_CHARS = 500  # characters of each passage shown to the model
PASSAGES_SHOWN = 5  # passages shown to the model
SEARCH_LIMIT = 10  # passages searched; this many are checked for a relevant hit

_STOP = frozenset(
    "the a an of or and to in is are for on by with that this it as be at from any all such has have not no "
    "its their whether does do per which where if may can shall into than other under over only also each "
    "between".split()
)


def is_draft(settings) -> bool:
    return str(getattr(settings, "answer_mode", STRICT) or STRICT).strip().lower() == DRAFT


def tighter(a: str, b: str) -> str:
    """The lower of two confidence levels ("" counts as the other one)."""
    order = {HIGH: 2, MEDIUM: 1, NEEDS: 0}
    if a not in order:
        return b
    if b not in order:
        return a
    return a if order[a] <= order[b] else b


def model_level(word: str) -> str:
    """The model's CONFIDENCE word as one of the three levels ("" when it gave none or an odd one)."""
    return _MODEL_LEVEL.get(re.sub(r"\s+", " ", (word or "").strip().lower()), "")


# -- the local search --------------------------------------------------------------------------------------
@dataclass
class SearchResult:
    """One local search of the index for one question and agency (no model, no network)."""

    terms: str = ""
    passages: list = field(default_factory=list)  # best passages of any origin, for the model
    own_checked: int = 0  # own-site passages looked at
    own_hits: int = 0  # of them, passages that match every scan pattern of the register row
    all_hits: int = 0  # relevant passages of any origin among the best ones
    available: bool = False  # an index with passages exists

    def line(self) -> str:
        if not self.available:
            return "index search: no index available"
        return (
            f"index search for “{self.terms}”: {self.own_checked} own-site passages, "
            f"{self.own_hits} relevant; {self.all_hits} relevant among the best {len(self.passages)}"
        )


def search_terms(req, question) -> str:
    """Words from the question's Check and Evidence text (the register row), else from the question's own
    methodology and evidence requirement."""
    parts = [req.check, req.evidence] if req is not None and (req.check or req.evidence) else []
    if not parts and question is not None:
        parts = [question.text, question.methodology, question.evidence_requirement]
    words = re.findall(r"[A-Za-z]{4,}", " ".join(parts).lower())
    return " ".join(dict.fromkeys(w for w in words if w not in _STOP))


def is_relevant(text: str, patterns) -> bool:
    """A passage is relevant when it matches EVERY scan pattern of the question's register row (the same test
    the full-text scan uses for a zero). A question with no patterns has no such test: nothing is relevant."""
    if not patterns:
        return False
    return all(re.search(p, text or "", re.I) for p in patterns)


_OPEN: dict = {}
_OPEN_LOCK = threading.Lock()


def _open(outputs_root, opener):
    """One open index per file for the whole run: a Step 2 asks hundreds of questions, and each search would
    otherwise open (and keep) its own connection. A connection sees what another one commits."""
    key = str(outputs_root)
    with _OPEN_LOCK:
        if key not in _OPEN:
            _OPEN[key] = opener(outputs_root)
        return _OPEN[key]


def local_search(
    outputs_root, *, city: str, agency: str, req=None, question=None, shared_agency: str = ""
) -> SearchResult:
    """Search the local index for `agency` in `city`: own-site passages (for the absence decision) and the best
    passages of any origin (for the model). Safe when there is no index: an empty, unavailable result."""
    result = SearchResult(terms=search_terms(req, question))
    try:
        from asics_agent.crawl.index import index_path, open_index

        path = index_path(outputs_root)
        if not Path(path).exists() or not result.terms:
            return result
        index = _open(outputs_root, open_index)
        patterns = list(req.scan) if req is not None else []
        own = index.search(
            result.terms, agency=agency, city=city, origin="own_site", limit=SEARCH_LIMIT
        )
        best = []
        for name in dict.fromkeys(a for a in (agency, shared_agency) if a):
            best += index.search(result.terms, agency=name, city=city, limit=SEARCH_LIMIT)
        best.sort(key=lambda p: -p.score)
        result.available = True
        result.own_checked = len(own)
        result.own_hits = sum(is_relevant(p.text, patterns) for p in own)
        result.passages = best[:SEARCH_LIMIT]
        result.all_hits = sum(is_relevant(p.text, patterns) for p in result.passages)
    except Exception:  # a missing or damaged index never stops an answer
        return result
    return result


def search_block(result: SearchResult) -> str:
    """The extra block for the model: the top passages with URL, copy mark and origin. A lead, not a source:
    the quote rule is unchanged (a positive score needs a quote from a Citation Sheet source)."""
    if not result.passages:
        return ""
    lines = [
        "--- LOCAL SEARCH (passages from the saved pages of this agency and the Citation Sheet; terms: "
        f"{result.terms[:200]}) ---",
        "These are leads from a local search, not sources. A positive score still needs a word-for-word quote "
        "from one of the CITATION SHEET SOURCES above (or read with read_citation). If a passage here is "
        "decisive but is not in a Citation Sheet source, name its URL in missing_evidence.",
    ]
    for p in result.passages[:PASSAGES_SHOWN]:
        copy = p.copy_type or "live copy"
        where = f", {p.location}" if p.location else ""
        text = re.sub(r"\s+", " ", p.text)[:PASSAGE_CHARS]
        lines.append(f"[{p.origin or 'unknown'} | {copy} | {p.url}{where}] {text}")
    return "\n".join(lines) + "\n"


# -- confidence --------------------------------------------------------------------------------------------
@dataclass
class Facts:
    """What the confidence rules read: the score, the status, the zero gate, the crawl, the search, the copies."""

    score: float | None
    answered: bool = False  # status "Answered ..." (a quote was found word for word)
    quote_found: bool = False
    zero_kind: str = ""  # from the register: absence | condition | mixed | none
    zero_state: str = (
        ""  # allowed | blocked_by_scan | missing | unreadable | no_rule | "" (no register row)
    )
    crawl: str = ""  # complete | complete with gaps (gaps) | incomplete | none
    own_hits: int = 0
    archived: bool = False  # an archived copy or a partial scan stands behind the row
    capped: bool = (
        False  # a CONFIRM note caps the level at Medium (an undated Law/Policy source ...)
    )
    model: str = (
        ""  # the model's own level, already mapped (High | Medium | Needs confirmation | "")
    )

    @property
    def required_present(self) -> bool:
        """Every required source is in the sheet and opened (or the question requires none)."""
        return self.zero_state in ("", "allowed", "blocked_by_scan", "no_rule")


def confidence(f: Facts) -> tuple[str, str]:
    """(level, why) for a drafted row. A row with no draft score is always Needs confirmation."""
    if f.score is None:
        return NEEDS, "no draft score: the evidence is partial or doubtful"
    if float(f.score) > 0:
        if not f.answered:
            level, why = NEEDS, "partial evidence: the best-supported band"
        elif f.quote_found and f.required_present and not f.archived:
            level, why = HIGH, "a quote was found and every required source is present"
        else:
            gaps = []
            if not f.quote_found:
                gaps.append("no quote could be checked")
            if not f.required_present:
                gaps.append("a required source is missing or did not open")
            if f.archived:
                gaps.append("a source is an archived copy or a partial scan")
            level, why = MEDIUM, "answered, but " + "; ".join(gaps)
    else:
        absent = f.zero_kind in ("absence", "mixed")
        if (
            absent
            and f.own_hits == 0
            and f.required_present
            and f.zero_state != "blocked_by_scan"
            and f.crawl == "complete"
            and not f.archived
        ):
            level, why = (
                MEDIUM,
                "no evidence found: every required document present, own-site search empty, crawl complete",
            )
        else:
            reasons = []
            if not absent:
                reasons.append("the methodology's zero is not an absence test")
            if f.own_hits:
                reasons.append(f"{f.own_hits} relevant own-site passage(s) found")
            if f.zero_state == "blocked_by_scan":
                reasons.append("the full-text scan found relevant text")
            if f.zero_state == "missing":
                reasons.append("a required source is missing")
            if f.zero_state == "unreadable":
                reasons.append("a required source did not open")
            if f.crawl != "complete":
                reasons.append(f"site crawl {f.crawl or 'not run'}")
            if f.archived:
                reasons.append("an archived copy or partial scan is involved")
            level, why = NEEDS, "zero not fully supported: " + "; ".join(reasons or ["unknown gap"])
    if f.capped:
        level = tighter(level, MEDIUM)
    if f.model:
        level = tighter(level, f.model)
    if f.score is not None and float(f.score) == 0 and level == HIGH:  # a zero is never High
        level = MEDIUM
    return level, why


def priority(level: str, score, why: str = "") -> int | None:
    """Review priority, 1 = check first. None when the row needs no review (High).

    1  partial or doubtful evidence (a positive draft, or no draft score)
    2  a zero whose support is incomplete in a way that matters (relevant text found, a required source did not open)
    3  a zero with a gap only in the documents or the crawl: confirm in bulk
    4  a Medium zero: confirm in bulk, last
    """
    if level == HIGH:
        return None
    zero = score is not None and float(score) == 0
    if level == MEDIUM:
        return 4 if zero else 2
    if not zero:
        return 1
    return 2 if re.search(r"relevant|did not open|scan found|archived", why or "") else 3


def in_review_queue(level: str, score) -> bool:
    """Needs confirmation rows, and Medium zeros."""
    return level == NEEDS or (level == MEDIUM and score is not None and float(score) == 0)


# -- the "What I checked" record ---------------------------------------------------------------------------
def what_i_checked(
    *,
    sources_read=(),
    search: SearchResult | None = None,
    crawl: str = "",
    missing=(),
    unreadable=(),
    archived=(),
    basis: str = "",
) -> str:
    """One plain record of what supports the score and what does not (written next to the confidence)."""
    parts = []
    if basis:
        parts.append(f"Basis: {basis}")
    parts.append("Sources read: " + (", ".join(sources_read) if sources_read else "none"))
    if search is not None:
        parts.append("Local " + search.line())
    parts.append(f"Site crawl: {crawl or 'not run'}")
    if missing:
        parts.append("Missing: " + ", ".join(missing))
    if unreadable:
        parts.append("Did not open: " + ", ".join(unreadable))
    if archived:
        parts.append("Archived or partial copies: " + ", ".join(archived))
    return " | ".join(parts)


def to_check(*, urls=(), terms: str = "", missing=(), unreadable=(), where: str = "") -> str:
    """What a reviewer should look at: pages, documents and search terms."""
    parts = []
    if where:
        parts.append(where)
    if urls:
        parts.append("Open: " + "; ".join(urls))
    if missing:
        parts.append("Find: " + ", ".join(missing))
    if unreadable:
        parts.append("Open by hand: " + ", ".join(unreadable))
    if terms:
        parts.append("Search for: " + terms[:160])
    return " | ".join(parts) or "Read the cited source and the question's methodology."


def model_left_blank(notes: str) -> bool:
    """Did the model itself leave the score blank for the reviewer ("SCORE-BLANK: ..." in its notes)? That choice
    stands: the code never turns it into a 0. The row is Needs confirmation with Review Priority 1."""
    return bool(re.search(r"SCORE-BLANK\s*:", notes or "", re.I))


def zero_fallback_allowed(req, zero_state: str, own_hits: int) -> bool:
    """May the code write a draft 0 when the model proposed none? Only for a question whose methodology
    defines a zero for absence, when no relevant passage was found and the full-text scan did not block it."""
    return (
        req is not None
        and getattr(req, "zero_kind", "") in ("absence", "mixed")
        and own_hits == 0
        and zero_state != "blocked_by_scan"
    )


# -- FORMAT FACTS: what the saved copies are, from the files, not from the model's reading -------------------
_FORMAT_WORDS = re.compile(
    r"searchab|machine[- ]readable|text[- ]readable|readable format|scanned|image[- ]only|non-?searchable",
    re.I,
)
_PAGE_MARK = re.compile(r"(?m)^\[page (\d+)\]\s*$")
MIN_WORDS = 20  # a copy with fewer words than this has no readable text to speak of


def mentions_format(*texts) -> bool:
    """Does the question's methodology or evidence requirement turn on the document's format?"""
    return any(_FORMAT_WORDS.search(t or "") for t in texts)


def format_fact(source, text: str) -> dict:
    """What one saved copy is: {"kind", "readable", "pages", "copy", "note"}, from its text and its copy mark."""
    from asics_agent.links import marks

    pages = max((int(n) for n in _PAGE_MARK.findall(text or "")), default=0)
    url = (getattr(source, "url", "") or "").split("?")[0].lower()
    kind = "PDF" if url.endswith(".pdf") or pages else "web page or document"
    copy = getattr(source, "copy_type", "") or "plain HTTP"
    if marks.is_claude_read(copy):
        readable = False
        note = "a scanned image whose text Claude transcribed: the original is not searchable"
    elif len((text or "").split()) < MIN_WORDS:
        readable = False
        note = "no readable text could be extracted from the saved copy"
    else:
        readable = True
        note = "text-readable (the text was extracted from the file): searchable"
    return {"kind": kind, "readable": readable, "pages": pages, "copy": copy, "note": note}


def format_facts(items) -> str:
    """The FORMAT FACTS line for the model: [(Source, full text)] -> one line. A "searchable" or "text-readable"
    condition is credited from these facts (the model cannot see a file's format in an excerpt)."""
    parts = []
    for source, text in items:
        f = format_fact(source, text)
        pages = f", {f['pages']} page(s)" if f["pages"] else ""
        parts.append(f"{source.citation_id}: {f['kind']}, {f['note']}{pages}, copy: {f['copy']}")
    if not parts:
        return ""
    return (
        "FORMAT FACTS (worked out by code from the saved copies): "
        + "; ".join(parts)
        + ". If a condition asks only that a document be searchable or text-readable, credit it from these "
        "facts for the source you cite: a source that is text-readable meets it; a scanned image does not. "
        "The content condition (what the document says) still needs the text and a quote.\n"
    )
