"""What goes into a decision call, as pure code (no network, no model): cleaning the page text, counting tokens, cutting a
very long text into windows, and writing the questions.

* `clean_pages` takes out the lines that sit on many pages of one site (menus, search boxes, accessibility tools), keeping each
  such line once, on the first page that holds it. Every line taken out is kept in the result so a person can read the list.
* `estimate_tokens` is an ESTIMATE, not Google's count: Latin text at 4 characters per token, Kannada and other
  Indic text at 1.5 characters per token (a guess; the real count comes back in the reply's usage).
* `split_windows` cuts a text that does not fit into windows at line boundaries, with a small overlap.
* `question_payload` writes one yes/no question per scored question (full wording, or lean without the methodology).
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from asics_agent.crawl.decide import QuestionInfo
from asics_agent.gemini_decisions import INPUT_TOKEN_LIMIT, noul_question, question_keys

LATIN_CHARS_PER_TOKEN = 4.0
WIDE_CHARS_PER_TOKEN = 1.5  # Kannada and other scripts from U+0900 up: a guess, to be checked against the reply's count
WIDE_FROM = 0x0900
KANNADA = (0x0C80, 0x0CFF)


def estimate_tokens(text: str) -> int:
    wide = sum(1 for c in text if ord(c) >= WIDE_FROM)
    return int((len(text) - wide) / LATIN_CHARS_PER_TOKEN + wide / WIDE_CHARS_PER_TOKEN) + 1


def kannada_share(text: str) -> float:
    return sum(1 for c in text if KANNADA[0] <= ord(c) <= KANNADA[1]) / max(1, len(text))


def input_budget(question_tokens: int, margin: int = 2000) -> int:
    """Tokens left for the page when the questions take `question_tokens` (the limit is shared)."""
    return max(0, INPUT_TOKEN_LIMIT - question_tokens - margin)


# -- cleaning ---------------------------------------------------------------------------------------------------
NOTICE_WORDS = re.compile(
    r"\b(notice|tender|circular|order|last date|deadline|vacanc|recruit|invit|holiday|closed|shutdown|"
    r"interruption|public notice|announcement|rti|budget|bye-?law|act|rules?)\b",
    re.I,
)
SENTENCE_WORDS = 8  # a repeated line of at least this many words, with a digit or a notice word, is kept
MIN_PAGES = 20  # a group of fewer pages than this is not cleaned: the counts mean little
SHARE = 0.30  # a line on at least this share of a group's pages is a menu line
MIN_COUNT = 5  # ... and on at least this many pages


def _norm(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


LINK = re.compile(r"\[https?://[^\]]*\]")
MAX_LINKS = 2  # a line with more links than this is a link list (a menu), whatever else it says


def _protected(line: str) -> bool:
    """A repeated line that looks like a notice or a statement: at least SENTENCE_WORDS words of prose (addresses taken out),
    at most MAX_LINKS links, and a digit or a notice word in the prose."""
    if len(LINK.findall(line)) > MAX_LINKS:
        return False
    prose = LINK.sub(" ", line)
    if len(prose.split()) < SENTENCE_WORDS:
        return False
    return bool(re.search(r"\d", prose)) or bool(NOTICE_WORDS.search(prose))


@dataclass
class CleanResult:
    texts: dict[str, str] = field(default_factory=dict)  # key -> cleaned text
    removed: dict[str, list[str]] = field(default_factory=dict)  # key -> the lines taken out of that page
    notice_like: list[tuple[str, int, str]] = field(default_factory=list)  # (line, pages it sits on, the page that keeps it): repeated lines that look like a notice, for a person to read
    cleaned_groups: dict[str, int] = field(default_factory=dict)  # group -> pages
    skipped_groups: dict[str, int] = field(default_factory=dict)  # group -> pages (too few to clean)

    def chars_before(self, texts: dict[str, str]) -> int:
        return sum(len(t) for t in texts.values())

    def chars_after(self) -> int:
        return sum(len(t) for t in self.texts.values())


def clean_pages(texts: dict[str, str], *, share: float = SHARE, min_pages: int = MIN_PAGES, min_count: int = MIN_COUNT) -> CleanResult:
    """Clean the HTML pages of ONE site (`texts` = {page key: text}, in the order the pages were read). Pages are counted in two
    groups, Kannada-heavy (more than 20% Kannada letters) and the rest, because the two languages have their own menus.
    A repeated line stays on the FIRST page of its group that holds it, so a repeated notice is read at least once; the repeated lines
    that look like a notice (`_protected`) are listed in `notice_like`. A notice repeated on many pages is therefore LOST from all but the first.
    Do not pass documents (PDF, Excel): a header repeated in a PDF is part of that document."""
    res = CleanResult()
    groups: dict[str, list[str]] = {"kn": [], "other": []}
    for key, text in texts.items():
        groups["kn" if kannada_share(text) > 0.2 else "other"].append(key)
    for name, keys in groups.items():
        if not keys:
            continue
        if len(keys) < min_pages:
            res.skipped_groups[name] = len(keys)
            for k in keys:
                res.texts[k], res.removed[k] = texts[k], []
            continue
        res.cleaned_groups[name] = len(keys)
        count: Counter = Counter()
        for k in keys:
            count.update({_norm(ln) for ln in texts[k].splitlines() if _norm(ln)})
        need = max(min_count, share * len(keys))
        repeated = {ln for ln, n in count.items() if n >= need}
        seen: set[str] = set()
        for k in keys:
            out, gone = [], []
            for raw in texts[k].splitlines():
                line = _norm(raw)
                if not line:
                    out.append("")
                    continue
                if line in repeated and not line.startswith("SOURCE URL:"):
                    if line in seen:
                        gone.append(line)
                        continue
                    seen.add(line)  # the first page of the group keeps it
                    if _protected(line):
                        res.notice_like.append((line, count[line], k))
                    out.append(raw)
                    continue
                out.append(raw)
            res.texts[k] = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
            res.removed[k] = gone
    return res


# -- windows ----------------------------------------------------------------------------------------------------
@dataclass
class Windows:
    parts: list[str]
    dropped_tokens: int = 0  # estimated tokens left out because more than `max_windows` would be needed

    @property
    def cut(self) -> bool:
        return self.dropped_tokens > 0


def split_windows(text: str, max_tokens: int, *, overlap_tokens: int = 500, max_windows: int = 3) -> Windows:
    """The text as one window when it fits `max_tokens`, else windows cut at line ends, each about `max_tokens`, each starting
    with the last lines of the one before (about `overlap_tokens`). More than `max_windows` are not made: the rest is counted
    in `dropped_tokens` (a person must read it)."""
    if max_tokens < 100:
        raise ValueError("max_tokens is too small for a window")
    if estimate_tokens(text) <= max_tokens:
        return Windows([text])
    step = max_tokens
    lines = []
    for line in text.splitlines():
        while estimate_tokens(line) > step:  # one huge line: cut it by characters
            cut = max(1, int(len(line) * step / estimate_tokens(line)))
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    parts: list[str] = []
    cur: list[str] = []
    used = 0
    i = 0
    while i < len(lines):
        t = estimate_tokens(lines[i]) + 1
        if cur and used + t > step:
            if len(parts) + 1 >= max_windows:  # this window is the last one: what is left is dropped
                parts.append("\n".join(cur))
                dropped = sum(estimate_tokens(ln) + 1 for ln in lines[i:])
                return Windows(parts, dropped)
            parts.append("\n".join(cur))
            back, tail = 0, []
            for ln in reversed(cur):
                back += estimate_tokens(ln) + 1
                if back > overlap_tokens:
                    break
                tail.insert(0, ln)
            cur, used = list(tail), sum(estimate_tokens(ln) + 1 for ln in tail)
            if used + t > step:  # the overlap leaves no room for the next line: start clean (no endless loop)
                cur, used = [], 0
            continue
        cur.append(lines[i])
        used += t
        i += 1
    if cur:
        parts.append("\n".join(cur))
    return Windows(parts)


# -- the input and the questions --------------------------------------------------------------------------------
PREAMBLE = (
    "Below is the text of ONE page or document from the website of a public agency in India (it may be in English or Kannada). "
    "A researcher is looking for pages that hold the evidence for a question. For each question, answer yes if THIS PAGE ITSELF "
    "holds what the researcher needs (not a menu link to it, not a page that only mentions the topic); answer no otherwise.\n\n"
)  # draft wording: to be tuned on the offline test


INPUT_VERSION = "2"  # part of the decision cache key: change it when the preamble or the header lines change


def build_input(page_text: str, *, title: str = "", site: str = "") -> str:
    """The input of a call: one string. The text blocks of the API are joined with no separator, so the string ends with a newline.
    `site` (the agency's name) and `title` (the page's title) are header lines; both are left out when empty (the offline
    replay sent neither)."""
    head = (f"WEBSITE OF: {site}\n" if site else "") + (f"PAGE TITLE: {title}\n" if title else "")
    return f"{PREAMBLE}{head}PAGE TEXT:\n{page_text.rstrip()}\n"


def question_instructions(q: QuestionInfo, *, lean: bool = False) -> str:
    """Full: wording, how it is scored (methodology), the evidence the bank asks for and the document check. Lean: no methodology."""
    parts = [f"Question {q.code}: {q.text}".strip()]
    if q.methodology and not lean:
        parts.append(f"How it is scored: {q.methodology}")
    if q.evidence:
        parts.append(f"Evidence needed: {q.evidence}")
    if q.check:
        parts.append(f"Document check: {q.check}")
    return "\n".join(parts)


@dataclass
class QuestionPayload:
    questions: dict[str, dict]  # key -> yes/no question, ready for the call
    codes: dict[str, str]  # key -> question code
    tokens: int  # estimated tokens of all the questions


def question_payload(questions: list[QuestionInfo], *, lean: bool = False) -> QuestionPayload:
    codes = question_keys([q.code for q in questions])
    by_code = {c: k for k, c in codes.items()}
    out = {by_code[q.code]: noul_question(question_instructions(q, lean=lean)) for q in questions}
    tokens = sum(estimate_tokens(v["instructions"]) + estimate_tokens(k) + 12 for k, v in out.items())  # 12: the type field and JSON frame
    return QuestionPayload(out, codes, tokens)
