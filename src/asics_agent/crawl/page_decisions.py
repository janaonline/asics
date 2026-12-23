"""The decision tool for the site crawl (build 5a): which pages the crawl read are worth a Citation Sheet row.

`run_site_crawl` (agents/links_builder.py) calls this only when the tool is on for the run (the setting `site_decisions`, or the
run's own tick); a crawl with it off never reaches this file.

What it does, per agency, after the crawl has read its pages:
  1. For every page the crawl read (status done) it builds ONE input: the RAW page text (no menu cleaning is sent; with the
     setting `site_decisions_header` on, also the agency's name and the page title above it; off by default), and asks the Decisions API (gemini-decision-2) the agency type's scored questions in the lean
     wording. The answer for a question is the probability that THIS page holds what the question needs (p_yes).
  2. A pair (page, question) is kept when p_yes >= `site_decisions_p_min` (0.5). A page is kept when ANY question that is not a
     gate passes.
  3. A gate question is a page property, not evidence (DPG 3, "does the site work", passed on 97 to 100% of the test pages).
     DPG 3 is always one; any other question that passes on more than 30% of the agency's decided pages (and at least 30
     pages were decided) is a gate for this run. Gate questions are left out of the keep rule and of the kept question codes.
  4. Kept pages are ranked (best p, then number of questions passing, then shallow, then first seen). The first
     `site_decisions_keep_per_agency` go to the source assessor; the rest are "kept, not assessed: cap".

Pages the tool cannot judge are never silently dropped; each gets a status the portal shows (build 5c):
  not decided: budget | time | scan | image only | no text | error | blocked      and, decided but flagged, "too long".

Money: every call is checked BEFORE it is sent against two caps (this agency, this run); a call that would pass a cap is
not made. A rerun costs nothing for a page whose text, questions and model are unchanged (cache by hash of the exact input).

The decision step never sees the team's links: the only addresses in a request are the site's own, inside the page text.
"""

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from asics_agent import decision_text as dt
from asics_agent.crawl import state
from asics_agent.gemini import BudgetExceeded
from asics_agent.gemini_decisions import (
    KEY_ENV,
    DecisionBlocked,
    DecisionError,
    InputTooLarge,
    Spend,
)

DECIDED = "decided"
NOT_BUDGET = "not decided: budget"
NOT_TIME = "not decided: time"
NOT_SCAN = "not decided: scan"
NOT_IMAGE = "not decided: image only"
NOT_TEXT = "not decided: no text"
NOT_ERROR = "not decided: error"
NOT_BLOCKED = "not decided: blocked"

KEPT, KEPT_OVER_CAP, NOT_KEPT = 1, 2, 0  # the `kept` column
SAFETY = 1.25  # the money check counts our token estimate times this (the estimate is a guess)
CALL_USD = 0.0017  # the real average cost of one call in the offline test (run1: $0.94 for 528 calls of mixed size)
HEAD = 5  # how many addresses a summary names per reason


class DecisionSetupError(RuntimeError):
    """The tool is on but cannot run (for example the key is not set). The run must not start."""


# -- setup check ---------------------------------------------------------------------------------------------------
def effective(settings):
    """The settings for THIS run: the portal tick (RunOptions.site_decisions) overrides the setting when it is given."""
    import dataclasses

    from asics_agent.run_options import current_options

    opt = current_options().site_decisions
    if opt is None or bool(opt) == bool(getattr(settings, "site_decisions", False)):
        return settings
    return dataclasses.replace(settings, site_decisions=bool(opt))


def preflight(settings, env=None) -> list[str]:
    """Plain-English problems that stop the tool from running; [] when it is ready (or off). Never shows the key."""
    if not getattr(settings, "site_decisions", False):
        return []
    from asics_agent import decision_key

    out = []
    if not decision_key.get(env):
        out.append(
            f"The decision tool is turned on, but the Gemini key is not set. Paste the key in the box under the tick "
            f"(it is kept in memory only), or set {KEY_ENV} in the terminal that starts the app "
            f"(type: export {KEY_ENV}=<your key>) and start the app again; or turn the decision tool off. "
            f"The run was not started."
        )
    if getattr(settings, "site_decisions_budget_agency_usd", 0) <= 0 or getattr(settings, "site_decisions_budget_run_usd", 0) <= 0:
        out.append("The decision tool's money caps (per agency and per run) must be above 0.")
    if getattr(settings, "site_assess_budget_agency_usd", 1) <= 0 or getattr(settings, "site_assess_budget_run_usd", 1) <= 0:
        out.append("The source assessor's money caps for the decision tool (per agency and per run) must be above 0.")
    if int(getattr(settings, "site_crawl_parent_pages", 1)) <= 0:
        out.append("The parent page cap (site_crawl_parent_pages) must be above 0.")
    return out


def require_ready(settings, env=None) -> None:
    """Raises DecisionSetupError, with the whole message, when the tool is on and not ready. Does nothing when it is off."""
    problems = preflight(settings, env)
    if problems:
        raise DecisionSetupError("\n".join(problems))


def run_blockers(settings, options=None, env=None) -> list[str]:
    """What stops a run with these run options from starting (used by the portal, the command line and the runner)."""
    import dataclasses

    opt = getattr(options, "site_decisions", None)
    on = bool(getattr(settings, "site_decisions", False)) if opt is None else bool(opt)
    if not on:
        return []
    return preflight(dataclasses.replace(settings, site_decisions=True), env)


def expected_cost(settings, agencies: int = 1) -> dict:
    """What to show next to the portal tick: an ESTIMATE of the decision cost and the hard stops. One call per page or document
    read, at the real average of CALL_USD; the agency cap bounds it."""
    calls = int(settings.site_crawl_parent_pages) + int(settings.site_crawl_doc_pages)
    per_agency = min(calls * CALL_USD, settings.site_decisions_budget_agency_usd)
    return {
        "calls_per_agency": calls,
        "expected_per_agency_usd": round(per_agency, 2),
        "expected_usd": round(per_agency * agencies, 2),
        "stop_agency_usd": settings.site_decisions_budget_agency_usd,
        "stop_run_usd": settings.site_decisions_budget_run_usd,
        "assessor_stop_agency_usd": settings.site_assess_budget_agency_usd,
        "assessor_stop_run_usd": settings.site_assess_budget_run_usd,
        "keep_per_agency": settings.site_decisions_keep_per_agency,
    }


# -- money ----------------------------------------------------------------------------------------------------------
class Caps:
    """Two money caps (US$) checked together BEFORE every call: this agency's and the run's. `run` is shared by all agencies of
    a run. A call that has passed the check counts as spent (pending) until its real cost is added, so several workers cannot
    all pass the same last dollar. Same interface as gemini_decisions.Spend, so the client takes it as its budget."""

    def __init__(self, agency_usd: float, run: Spend):
        self.agency = Spend(agency_usd)
        self.run = run
        self._pending = 0.0
        self._lock = threading.Lock()
        self._mine = threading.local()

    @property
    def spent(self) -> float:
        return self.agency.spent

    @property
    def calls(self) -> int:
        return self.agency.calls

    def reserve_check(self, est_usd: float) -> None:
        with self._lock:
            if self.agency.spent + self._pending + est_usd > self.agency.max_usd:
                raise BudgetExceeded(
                    f"this agency's decision cap of ${self.agency.max_usd:.2f} would be passed "
                    f"(${self.agency.spent:.4f} spent in {self.agency.calls} calls)"
                )
            if self.run.spent + self._pending + est_usd > self.run.max_usd:
                raise BudgetExceeded(
                    f"the run's decision cap of ${self.run.max_usd:.2f} would be passed (${self.run.spent:.4f} spent)"
                )
            self._pending += est_usd
            self._mine.est = est_usd

    def add(self, usd: float) -> None:
        self.release()
        self.agency.add(usd)
        self.run.add(usd)

    def release(self) -> None:
        """Give back the reservation of this thread's last check (after a call that failed, or once its cost is added)."""
        est = getattr(self._mine, "est", 0.0)
        if est:
            with self._lock:
                self._pending = max(0.0, self._pending - est)
            self._mine.est = 0.0


# -- cache ----------------------------------------------------------------------------------------------------------
class DecisionCache:
    """One small JSON file per input hash in `folder` (the run's cache folder). Shared by every agency and every rerun."""

    def __init__(self, folder: Path | str):
        self.folder = Path(folder)

    def _file(self, key: str) -> Path:
        return self.folder / f"{key}.json"

    def get(self, key: str) -> dict | None:
        try:
            data = json.loads(self._file(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("answers"), dict) else None

    def put(self, key: str, value: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self._file(key).with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._file(key))


def cache_key(model: str, questions_hash: str, input_text: str, header: bool = False) -> str:
    """Hash of everything that decides the answer: model, input wording version, the question set, whether the header
    (agency name and page title) is on, and the exact input."""
    h = hashlib.sha256()
    for part in (model, dt.INPUT_VERSION, questions_hash, f"header={int(bool(header))}", input_text):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:32]


# -- questions ------------------------------------------------------------------------------------------------------
def questions_for(parastatal, settings, bank: dict | None = None) -> list:
    """The scored (non-rollup) questions that apply to this agency's type and flags, as QuestionInfo. Read only."""
    from asics_agent import applicability
    from asics_agent.categories import load_bank
    from asics_agent.crawl import decide

    bank = bank if bank is not None else load_bank(settings)[0]
    return [q for q in decide.questions_from_bank(bank) if applicability.applies_to(bank[q.code], parastatal)]


def _norm_code(code: str) -> str:
    return " ".join(str(code).upper().split())


# -- the run ----------------------------------------------------------------------------------------------------------
@dataclass
class DecisionRun:
    agency: str = ""
    decided: int = 0
    calls: int = 0
    cache_hits: int = 0
    usd: float = 0.0
    counts: dict = field(default_factory=dict)  # status -> pages
    examples: dict = field(default_factory=dict)  # status -> first addresses
    too_long: int = 0
    gates_known: list = field(default_factory=list)
    gates_dynamic: dict = field(default_factory=dict)  # code -> share of decided pages that passed it
    kept: list = field(default_factory=list)  # page keys sent on to the assessor, best first
    kept_over_cap: list = field(default_factory=list)
    stopped: str = ""  # "budget" / "time" when the pass ended early


def read_text(p) -> str:
    try:
        return Path(p.content_path).read_text(encoding="utf-8", errors="replace") if p.content_path else ""
    except OSError:
        return ""


def _count(run: DecisionRun, status: str, url: str) -> None:
    run.counts[status] = run.counts.get(status, 0) + 1
    ex = run.examples.setdefault(status, [])
    if len(ex) < HEAD:
        ex.append(url)


def run_decisions(
    db,
    *,
    agency: str,
    questions: list,
    client,
    settings,
    caps: Caps,
    cache: DecisionCache,
    existing_keys=frozenset(),
    clock=time.monotonic,
    read=read_text,
) -> DecisionRun:
    """Decide every page the crawl read, then apply the gate and keep rules. Writes one row per page to `db.decisions`
    and a summary to the state's meta ("decision_summary"). `client` is a GeminiDecisions (or anything with `.decide`);
    `caps` is checked before each call. Idempotent: a page already decided with the same input costs no call."""
    out = DecisionRun(agency=agency)
    model = settings.site_decisions_model
    header = bool(getattr(settings, "site_decisions_header", False))
    payload = dt.question_payload(list(questions), lean=True)
    qhash = hashlib.sha256(json.dumps(payload.questions, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    t0 = clock()
    todo = []  # (page, text)
    for p in db.pages():
        if p.status == state.SCAN:
            db.save_decision(p.key, status=NOT_SCAN, detail="a scanned PDF: the tool cannot read it; needs a human read")
            _count(out, NOT_SCAN, p.url)
        elif p.status == state.THIN:
            db.save_decision(p.key, status=NOT_IMAGE, detail="the crawl found almost no text on this page (an image or an index page)")
            _count(out, NOT_IMAGE, p.url)
        elif p.status == state.DONE:
            text = read(p)
            if not text.strip():
                db.save_decision(p.key, status=NOT_TEXT, detail="no saved text for this page")
                _count(out, NOT_TEXT, p.url)
            else:
                todo.append((p, text))
    # image-only pages: the body (after the repeated menu and footer lines are removed, for this measure only) is almost empty.
    html = {p.url: t for p, t in todo if p.kind == "page"}
    body = dt.clean_pages(html).texts if html else {}
    thin = int(settings.site_decisions_thin_tokens)
    ready = []
    for p, text in todo:
        measured = dt.estimate_tokens(body.get(p.url, text))
        if measured < thin:
            db.save_decision(
                p.key,
                status=NOT_IMAGE,
                detail=f"almost no text (about {measured} tokens after the menu and footer are removed): an image or a scan? A person should look",
            )
            _count(out, NOT_IMAGE, p.url)
        else:
            ready.append((p, text))
    ready.sort(key=lambda pt: (-pt[0].decision_raw, pt[0].depth, pt[0].seq, pt[0].url))  # the likeliest pages first: a cap cuts the least likely
    max_tokens = int(settings.site_decisions_max_page_tokens)
    deadline = float(settings.site_decisions_minutes) * 60
    stop = {"why": ""}

    def one(item):
        p, text = item
        cut = 0
        if dt.estimate_tokens(text) > max_tokens:
            text, cut = dt.split_windows(text, max_tokens, max_windows=1).parts[0], 1
        inp = dt.build_input(text, title=p.title, site=agency) if header else dt.build_input(text)
        est = dt.estimate_tokens(inp) + payload.tokens
        key = cache_key(model, qhash, inp, header)
        stored = db.decision(p.key)
        if stored and stored["status"] == DECIDED and stored["cache_key"] == key:
            return p, "reused", None
        hit = cache.get(key)
        if hit is not None:
            return p, "cache", {"answers": hit["answers"], "tokens": int(hit.get("tokens", 0)), "usd": 0.0, "cut": cut, "key": key}
        if stop["why"] == "time" or clock() - t0 > deadline:
            stop["why"] = "time"
            return p, NOT_TIME, {"detail": f"the decision pass reached its time cap of {settings.site_decisions_minutes:g} minutes"}
        try:
            rep = client.decide(inp, payload.questions, est_input_tokens=int(est * SAFETY))
        except BudgetExceeded as e:
            stop["why"] = stop["why"] or "budget"
            return p, NOT_BUDGET, {"detail": f"not decided: {e}"}
        except DecisionBlocked as e:
            return p, NOT_BLOCKED, {"detail": str(e)[:300]}
        except InputTooLarge as e:
            return p, NOT_ERROR, {"detail": str(e)[:300]}
        except DecisionError as e:
            return p, NOT_ERROR, {"detail": str(e)[:300]}
        finally:
            caps.release()
        answers = {payload.codes[a.key]: round(a.p_yes, 4) for a in rep.answers.values()}
        cache.put(key, {"answers": answers, "tokens": rep.input_tokens, "model": model})
        return p, "called", {"answers": answers, "tokens": rep.input_tokens, "usd": rep.usd, "cut": cut, "key": key}

    with ThreadPoolExecutor(max_workers=max(1, int(settings.site_decisions_workers))) as pool:
        for p, how, res in pool.map(one, ready):
            if how == "reused":
                out.decided += 1
                out.cache_hits += 1
                continue
            if how in ("cache", "called"):
                db.save_decision(
                    p.key, status=DECIDED, detail="decided on the first part only: the page is too long" if res["cut"] else "",
                    answers=json.dumps(res["answers"], ensure_ascii=False), cut=res["cut"], tokens=res["tokens"],
                    usd=res["usd"], cache_key=res["key"], from_cache=int(how == "cache"), model=model,
                )  # fmt: skip
                out.decided += 1
                out.cache_hits += how == "cache"
                out.calls += how == "called"
                out.too_long += res["cut"]
                continue
            db.save_decision(p.key, status=how, detail=res["detail"])
            _count(out, how, p.url)
    out.usd = round(caps.spent, 6)
    out.stopped = stop["why"]
    apply_rules(db, settings, out, existing_keys)
    db.set("decision_summary", _summary(out))
    return out


def apply_rules(db, settings, out: DecisionRun, existing_keys=frozenset()) -> None:
    """The gate rule and the keep rule on the decided pages of one agency (pure given the saved decisions; runs again freely)."""
    p_min = float(settings.site_decisions_p_min)
    rows = {k: r for k, r in db.decisions().items() if r["status"] == DECIDED}
    answers = {k: json.loads(r["answers"] or "{}") for k, r in rows.items()}
    asked: dict[str, int] = {}
    passed: dict[str, int] = {}
    for a in answers.values():
        for code, p in a.items():
            asked[code] = asked.get(code, 0) + 1
            passed[code] = passed.get(code, 0) + (p >= p_min)
    known = {_norm_code(c) for c in settings.site_decisions_known_gates}
    out.gates_known = sorted(c for c in asked if _norm_code(c) in known)
    out.gates_dynamic = {}
    if out.decided >= int(settings.site_decisions_gate_min_pages):
        for code, n in asked.items():
            share = passed[code] / n
            if _norm_code(code) not in known and share > float(settings.site_decisions_gate_share):
                out.gates_dynamic[code] = round(share, 3)
    gates = set(out.gates_known) | set(out.gates_dynamic)
    pages = {p.key: p for p in db.pages("status=?", (state.DONE,))}
    ranked = []
    for key, a in answers.items():
        live = {c: p for c, p in a.items() if c not in gates}
        ok = sorted(((p, c) for c, p in live.items() if p >= p_min), reverse=True)
        best = max(live.items(), key=lambda kv: kv[1]) if live else ("", 0.0)
        pg = pages.get(key)
        row = {"best_code": best[0], "best_p": best[1], "passing": len(ok), "kept_codes": ", ".join(c for _, c in ok)}
        if not ok:
            db.save_decision(key, kept=NOT_KEPT, keep_note="below the threshold (a gate question does not count)", **row)
        elif key in existing_keys:
            db.save_decision(key, kept=NOT_KEPT, keep_note="already a Citation Sheet row (kept as it is)", **row)
        else:
            ranked.append((-ok[0][0], -len(ok), pg.depth if pg else 0, pg.seq if pg else 0, key, row))
    ranked.sort()
    cap = int(settings.site_decisions_keep_per_agency)
    out.kept, out.kept_over_cap = [], []
    for i, (*_, key, row) in enumerate(ranked):
        if i < cap:
            db.save_decision(key, kept=KEPT, keep_note="kept", **row)
            out.kept.append(key)
        else:
            db.save_decision(key, kept=KEPT_OVER_CAP, keep_note=f"kept, not assessed: cap of {cap} pages per agency", **row)
            out.kept_over_cap.append(key)


def _summary(out: DecisionRun) -> dict:
    return {
        "agency": out.agency, "decided": out.decided, "calls": out.calls, "cache_hits": out.cache_hits, "usd": out.usd,
        "counts": out.counts, "examples": out.examples, "too_long": out.too_long, "gates_known": out.gates_known,
        "gates_dynamic": out.gates_dynamic, "kept": len(out.kept), "kept_over_cap": len(out.kept_over_cap), "stopped": out.stopped,
    }  # fmt: skip


# -- what run_site_crawl uses --------------------------------------------------------------------------------------------
_RUN_SPEND: dict[tuple[str, str], Spend] = {}
_RUN_LOCK = threading.Lock()


def run_spend(run_id: str, kind: str, max_usd: float) -> Spend:
    """The one money cap of a run for `kind` ("decisions" or "assessor"), shared by every agency of that run."""
    with _RUN_LOCK:
        return _RUN_SPEND.setdefault((str(run_id), kind), Spend(max_usd))


def forget_run(run_id: str) -> None:
    with _RUN_LOCK:
        for k in [k for k in _RUN_SPEND if k[0] == str(run_id)]:
            del _RUN_SPEND[k]


def default_client(settings, caps):
    """The real client. The key comes from decision_key (memory or the variable) through a private mapping."""
    from asics_agent import decision_key
    from asics_agent.gemini_decisions import GeminiDecisions

    return GeminiDecisions(settings.site_decisions_model, budget=caps, agent="site-decisions", env=decision_key.env_for_client())


@dataclass
class Chosen:
    """What the decision tool chose for one agency, in the shape run_site_crawl uses."""

    run: DecisionRun
    promoted: list = field(default_factory=list)  # promote.Promoted, best first (the ones that go to the assessor)
    over_cap: list = field(default_factory=list)  # promote.Promoted kept but past the keep cap
    codes: dict = field(default_factory=dict)  # page url -> kept question codes (new rows only)
    summary: dict = field(default_factory=dict)


def _decision_label(model: str, row: dict) -> str:
    best = f"best question {row['best_code']} (p_yes {row['best_p']:.2f})" if row["best_code"] else ""
    kept = f"questions kept: {row['kept_codes']}" if row["kept_codes"] else ""
    return f"Decision tool ({model}): {'; '.join(x for x in (best, kept) if x)}."


def choose_pages(db, rows, *, parastatal, settings, run_id, cache_dir, client_factory=None, clock=time.monotonic, read=read_text) -> Chosen:
    """Run the decision tool on the pages the crawl read and return the pages for the Citation Sheet. `rows` are the agency's
    existing Source rows: their pages are never decided again for a row and their rows are never changed. Raises
    DecisionSetupError when the tool is on and not ready. Writes the outcome of every page to the crawl db (Promotion text)."""
    from asics_agent.crawl.promote import Promoted
    from asics_agent.links.fetch_chain import norm_key

    require_ready(settings)
    questions = questions_for(parastatal, settings)
    caps = Caps(settings.site_decisions_budget_agency_usd, run_spend(run_id, "decisions", settings.site_decisions_budget_run_usd))
    client = default_client(settings, caps) if client_factory is None else client_factory(caps)
    have = {norm_key(s.url) for s in rows if getattr(s, "url", "")}
    existing = {
        p.key for p in db.pages() if p.key in have or (p.final_url and norm_key(p.final_url) in have)
    }
    out = run_decisions(
        db, agency=getattr(parastatal, "id", ""), questions=questions, client=client, settings=settings, caps=caps,
        cache=DecisionCache(Path(cache_dir) / "decisions"), existing_keys=frozenset(existing), clock=clock, read=read,
    )  # fmt: skip
    decisions = db.decisions()
    pages = {p.key: p for p in db.pages()}
    chosen = Chosen(run=out, summary=_summary(out))
    model = settings.site_decisions_model
    for rank, key in enumerate([*out.kept, *out.kept_over_cap], start=1):
        pg, d = pages[key], decisions[key]
        row = {"best_code": d["best_code"], "best_p": d["best_p"], "kept_codes": d["kept_codes"]}
        item = Promoted(pg, rank, "decision", round(float(d["best_p"]), 2), "decision")
        if key in out.kept:
            chosen.promoted.append(item)
            chosen.codes[pg.url] = [c.strip() for c in d["kept_codes"].split(",") if c.strip()]
            db.update(key, promotion=f"promoted: {item.label} {_decision_label(model, row)}", promoted_rank=rank)
        else:
            chosen.over_cap.append(item)
            db.update(key, promotion=f"not promoted: {d['keep_note']}", promoted_rank=0)
    for key, d in decisions.items():
        if d["status"] != DECIDED:
            db.update(key, promotion=f"not promoted: decision tool: {d['status']}", promoted_rank=0)
        elif d["kept"] == NOT_KEPT:
            db.update(key, promotion=f"not promoted: decision tool: {d['keep_note']}", promoted_rank=0)
    return chosen


def label_for(item, model: str, decisions: dict) -> str:
    """The origin label of a kept page (the part the ORIGIN regex reads, then the decision sentence)."""
    d = decisions.get(item.page.key, {})
    return f"{item.label} {_decision_label(model, d)}" if d else item.label


def needs_attention(parastatal, settings, chosen: Chosen, vetted, not_assessed, stats) -> list:
    """The Needs Attention block for one agency when the decision tool ran: plain-English Issue lines, short."""
    from asics_agent.models import Issue

    ref = getattr(parastatal, "id", "")
    out = chosen.run
    model = settings.site_decisions_model

    def line(severity, message):
        return Issue(phase="links", severity=severity, ref=ref, message=f"Decision tool: {message}")

    def names(urls):
        return ", ".join(list(urls)[:HEAD]) + (f" (and {len(urls) - HEAD} more)" if len(urls) > HEAD else "")

    issues = []
    read = out.decided + sum(out.counts.values())
    gates = [*out.gates_known, *(f"{c} (passed on {s:.0%} of pages)" for c, s in out.gates_dynamic.items())]
    issues.append(line(
        "info",
        f"{model} decided {out.decided} of {read} pages read; {len(out.kept)} kept and sent to the source assessor"
        + (f", {len(out.kept_over_cap)} more kept but not assessed (cap of {settings.site_decisions_keep_per_agency} per agency)" if out.kept_over_cap else "")
        + (f". Gate questions left out of the keep rule: {', '.join(gates)}" if gates else "")
        + f". Decision cost ${out.usd:.2f} of the ${settings.site_decisions_budget_agency_usd:.2f} agency cap "
        f"({out.calls} calls, {out.cache_hits} answered from earlier results; the run cap is ${settings.site_decisions_budget_run_usd:.2f}).",
    ))  # fmt: skip
    accepted = [s for _, s, _ in vetted if s and s.verification_status == "Verified" and s.use_for_answers]
    refused = [s.url if s else c.url for c, s, _ in vetted if not s or s.verification_status != "Verified" or not s.use_for_answers]
    if stats:
        issues.append(line(
            "info",
            f"the source assessor accepted {len(accepted)} of {len(vetted)} kept pages it read; {len(refused)} were not accepted "
            f"(for a person to look at). Its cost is an ESTIMATE of about ${stats['usd']:.2f} for {stats['pages']} pages "
            f"(stops: ${stats['cap_agency']:.2f} per agency, ${stats['cap_run']:.2f} per run; the real cost is on the usage page).",
        ))  # fmt: skip
    if refused:
        issues.append(line("info", f"kept by the tool but not accepted by the assessor: {names(refused)}"))
    if not_assessed:
        issues.append(line(
            "warning",
            f"{len(not_assessed)} kept page(s) were not assessed because the assessor's money cap was reached "
            f"(they have no Citation Sheet row; see Site Pages): {names([c.url for c in not_assessed])}",
        ))  # fmt: skip
    for status, what in (
        (NOT_BUDGET, "the decision money cap was reached"),
        (NOT_TIME, "the decision time cap was reached"),
        (NOT_ERROR, "Google returned an error or the page was too large"),
        (NOT_BLOCKED, "Google blocked the page text"),
    ):
        n = out.counts.get(status, 0)
        if n:
            issues.append(line("warning", f"{n} page(s) were not decided because {what}; a person should look: {names(out.examples.get(status, []))}"))
    for status, severity, what in (
        (NOT_SCAN, "info", "scanned PDF(s) the tool cannot read; a person must read them"),
        (NOT_IMAGE, "info", "page(s) with almost no text (an image or an empty page?); a person should look"),
        (NOT_TEXT, "info", "page(s) with no saved text"),
    ):
        n = out.counts.get(status, 0)
        if n:
            issues.append(line(severity, f"{n} {what}: {names(out.examples.get(status, []))}"))
    if out.too_long:
        issues.append(line("info", f"{out.too_long} page(s) were longer than {int(settings.site_decisions_max_page_tokens):,} tokens; only the first part was decided"))
    return issues
