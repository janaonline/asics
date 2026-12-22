"""OFFLINE REPLAY of the Decisions API on pages the old crawl already saved (no portal run, no page fetch).

MODEL SIDE. This module imports NO evaluation code (no eval_view, no eval_link_replay, no team links). It works on opaque
page ids. What the team cited is known only to `eval_decision_replay.py` (the scorer). Three guards:
  1. this file imports nothing from the evaluation side (a test reads the source to check);
  2. no function here takes an evaluation argument; the sample is chosen by the script from opaque ids;
  3. `GuardedDecisions` refuses a call if any forbidden string (the scorer's canary and the team-link tokens, held by the
     caller) is in any part of the request EXCEPT the page body (a team page may of course quote its own address).

Four variants, the same pages for each:
  A = raw page + full questions      B = cleaned page + full questions
  C = cleaned page + lean questions  D = raw page + lean questions
"""

import json
import os
import random
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from asics_agent import decision_text as dt
from asics_agent.crawl import decide
from asics_agent.gemini_decisions import (
    BudgetExceeded,
    DecisionError,
    GeminiDecisions,
    Spend,
    estimate_usd,
)
from asics_agent.link_replay import _folder

HARD_STOP_USD = 2.0
SAFETY = 1.25  # the pre-call check counts our token estimate times this (the estimate is a guess)
MAX_PAGE_TOKENS = 60_000  # a page above this is cut to its first window in the replay (and flagged)
VARIANTS = {
    "A": ("raw", False),
    "B": ("clean", False),
    "C": ("clean", True),
    "D": ("raw", True),
}  # variant -> (text, lean questions)


class LeakError(AssertionError):
    """A request held a string it must never hold."""


@dataclass
class SavedPage:
    id: int
    agency: str
    url: str
    kind: str  # "page" or "doc"
    title: str
    raw: str
    clean: str = ""
    language: str = ""  # "kn" when most of the text is Kannada, else "en"
    cut: bool = False  # the raw text was longer than the replay's page cap
    final_url: str = ""  # where the fetch ended (a redirect); the scorer may match on it


def load_saved_pages(run_dir: Path | str, agency: str, city: str | None = None, *, start_id: int = 0) -> list[SavedPage]:
    """Every page of the agency with saved text (status done), from its map database and crawl database, read only.
    HTML pages are cleaned together (the repeated-line rule needs the whole agency); documents are never cleaned."""
    folder = _folder(run_dir, city)
    seen: dict[str, tuple] = {}
    for suffix in (".map.db", ".db"):
        db = folder / "crawl" / f"{agency}{suffix}"
        if not db.exists():
            continue
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for url, kind, status, path, title, final in con.execute("SELECT url, kind, status, content_path, title, final_url FROM pages ORDER BY seq"):
                if status == "done" and path and os.path.exists(path):
                    seen.setdefault(url, (kind or "page", path, title or "", final or ""))
        finally:
            con.close()
    pages = []
    for i, (url, (kind, path, title, final)) in enumerate(seen.items(), start=start_id):
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        lang = "kn" if dt.kannada_share(text) > 0.2 else "en"
        pages.append(SavedPage(i, agency, url, kind, title, text, language=lang, final_url=final))
    html = {p.url: p.raw for p in pages if p.kind == "page"}
    cleaned = dt.clean_pages(html).texts if html else {}
    for p in pages:
        p.clean = cleaned.get(p.url, p.raw) if p.kind == "page" else p.raw
    return pages


def twin_pairs(pages: list[SavedPage]) -> list[tuple[int, int]]:
    """(english id, Kannada id) of pages whose addresses differ only by a final /en and /kn."""
    by_url = {p.url: p for p in pages}
    out = []
    for p in pages:
        if p.url.endswith("/kn") and (twin := by_url.get(p.url[:-3] + "/en")) is not None:
            out.append((twin.id, p.id))
    return out


def choose_sample(pages: list[SavedPage], must_ids: list[int], n_random: int, seed: int, n_twin_pairs: int = 10) -> list[int]:
    """Ids to send: `must_ids` first (opaque: the caller decides why), then `n_twin_pairs` English/Kannada twin pairs,
    then random pages, up to `n_random` other pages in all. Fixed seed. Pages with almost no text are never drawn."""
    rng = random.Random(seed)
    take = list(dict.fromkeys(must_ids))
    have = set(take)
    ok = {p.id for p in pages if len(p.raw.strip()) >= 200}
    twins = [t for t in twin_pairs(pages) if t[0] in ok and t[1] in ok and not (set(t) & have)]
    rng.shuffle(twins)
    extra: list[int] = []
    for en, kn in twins[:n_twin_pairs]:
        extra += [en, kn]
    pool = sorted(ok - have - set(extra))
    rng.shuffle(pool)
    extra += pool[: max(0, n_random - len(extra))]
    return take + extra[:n_random]


def questions_for_agency(agency_type: str, revenue_raising: bool, capex_mandate: bool, bank: dict | None = None) -> list:
    """The scored questions that apply to an agency of this type (an upper bound, as in the cost plan)."""
    from asics_agent import applicability
    from asics_agent.categories import load_bank
    from asics_agent.config import get_settings
    from asics_agent.models import Parastatal

    bank = bank if bank is not None else load_bank(get_settings())[0]
    p = Parastatal(id="X", name="X", type=agency_type, revenue_raising=revenue_raising, capex_mandate=capex_mandate)
    return [q for q in decide.questions_from_bank(bank) if applicability.applies_to(bank[q.code], p)]


def page_text_for(page: SavedPage, text: str, max_tokens: int = MAX_PAGE_TOKENS) -> tuple[str, bool]:
    """The text to send (cut to its first window when above the replay's cap) and whether it was cut."""
    if dt.estimate_tokens(text) <= max_tokens:
        return text, False
    return dt.split_windows(text, max_tokens, max_windows=1).parts[0], True


@dataclass
class Plan:
    """One call to make: a variant of a page."""

    variant: str
    page_id: int
    input: str
    est_tokens: int
    cut: bool
    n_questions: int


def header_of(pg: SavedPage, names: dict | None) -> dict:
    """The two header lines of the live tool's input (the agency's name and the page title); {} for the plain replay."""
    return {"site": names.get(pg.agency, pg.agency), "title": pg.title} if names is not None else {}


def build_plan(pages: dict[int, SavedPage], ids: list[int], questions_by_agency: dict[str, list], variants: str = "ABCD",
               max_page_tokens: int = MAX_PAGE_TOKENS, names: dict | None = None) -> tuple[list[Plan], dict]:
    """Calls in this order: for each page in `ids` order, every variant (so a stop leaves the same pages for all variants).
    Returns the plans and {(agency, lean): QuestionPayload}."""
    payloads = {(a, lean): dt.question_payload(qs, lean=lean) for a, qs in questions_by_agency.items() for lean in (False, True)}
    plans = []
    for pid in ids:
        pg = pages[pid]
        for v in variants:
            which, lean = VARIANTS[v]
            text, cut = page_text_for(pg, pg.raw if which == "raw" else pg.clean, max_page_tokens)
            inp = dt.build_input(text, **header_of(pg, names))
            pay = payloads[(pg.agency, lean)]
            plans.append(Plan(v, pid, inp, dt.estimate_tokens(inp) + pay.tokens, cut, len(pay.questions)))
    return plans, payloads


def estimate_plan(plans: list[Plan], model: str) -> dict:
    """{variant: {"calls", "tokens", "usd"}} plus "total", at the price in usage.PRICES (an estimate)."""
    out: dict = {}
    for pl in plans:
        d = out.setdefault(pl.variant, {"calls": 0, "tokens": 0, "usd": 0.0, "cut": 0})
        d["calls"] += 1
        d["tokens"] += pl.est_tokens
        d["usd"] += estimate_usd(model, pl.est_tokens)
        d["cut"] += pl.cut
    tot = {k: sum(v[k] for v in out.values()) for k in ("calls", "tokens", "usd", "cut")}
    return {**out, "total": tot}


class GuardedDecisions:
    """Wraps a client. Before any call it checks `forbidden` strings (opaque here: the caller gives them) against the
    whole request but the page body: the fixed wording around the page and every question. A hit raises LeakError and
    nothing is sent."""

    def __init__(self, client, forbidden):
        self._client = client
        self._forbidden = [f.lower() for f in forbidden if f]

    def check(self, frame: str, questions: dict) -> None:
        blob = (frame + "\n" + json.dumps(questions, ensure_ascii=False)).lower()
        for f in self._forbidden:
            if f in blob:
                raise LeakError("a request held a forbidden string outside the page body; nothing was sent")

    def decide(self, page_text: str, questions: dict, *, est_input_tokens: int = 0, header: dict | None = None):
        header = header or {}
        inp = dt.build_input(page_text, **header)
        self.check(dt.build_input("", **header), questions)  # the header (agency name, title) is checked like the fixed wording
        return self._client.decide(inp, questions, est_input_tokens=est_input_tokens)


@dataclass
class Reply:
    variant: str
    page_id: int
    answers: dict  # question code -> [p_yes, confidence]
    usd: float
    input_tokens: int
    estimated: bool = False
    error: str = ""


@dataclass
class RunResult:
    replies: list = field(default_factory=list)
    stopped: str = ""  # why the run stopped early ("" when it did not)


def run_plan(client: GuardedDecisions, plans: list[Plan], pages: dict[int, SavedPage], payloads: dict, spend: Spend,
             out_file: Path | None = None, progress=None, names: dict | None = None) -> RunResult:
    """Make the calls one by one. The budget is checked BEFORE each call (the client refuses a call whose estimate would
    cross the cap). Every reply is appended to `out_file` at once, so a stop loses nothing."""
    res = RunResult()
    done = set()
    if out_file and out_file.exists():
        for line in out_file.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["variant"], r["page_id"]))
            res.replies.append(Reply(**r))
    for n, pl in enumerate(plans, 1):
        if (pl.variant, pl.page_id) in done:
            continue
        pg = pages[pl.page_id]
        pay = payloads[(pg.agency, VARIANTS[pl.variant][1])]
        which = VARIANTS[pl.variant][0]
        text, _ = page_text_for(pg, pg.raw if which == "raw" else pg.clean)
        try:
            rep = client.decide(text, pay.questions, est_input_tokens=int(pl.est_tokens * SAFETY), header=header_of(pg, names))
        except BudgetExceeded as e:
            res.stopped = f"budget: {e}"
            break
        except LeakError:
            raise
        except DecisionError as e:  # a bad page does not stop the run; it is recorded
            r = Reply(pl.variant, pl.page_id, {}, 0.0, 0, error=str(e)[:300])
        else:
            answers = {pay.codes[a.key]: [a.p_yes, a.confidence] for a in rep.answers.values()}
            r = Reply(pl.variant, pl.page_id, answers, rep.usd, rep.input_tokens, rep.estimated)
        res.replies.append(r)
        if out_file:
            with out_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(r.__dict__, ensure_ascii=False) + "\n")
        if progress and n % 20 == 0:
            progress(f"{n}/{len(plans)} calls, ${spend.spent:.3f} spent")
    return res


def load_replies(path: Path) -> list[Reply]:
    return [Reply(**json.loads(x)) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


__all__ = ["GeminiDecisions", "Spend"]
