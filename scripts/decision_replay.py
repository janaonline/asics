"""Offline replay of the Gemini Decisions API (gemini-decision-2) on pages a saved run already holds.

    uv run python scripts/decision_replay.py --out <folder>                  # free: the dry run (estimate only). The default.
    GEMINI_API_KEY=... uv run python scripts/decision_replay.py --go --out <folder>   # the paid run ($2 hard stop)
    uv run python scripts/decision_replay.py --rescore <folder>              # score the saved replies again, free

Four variants on the same pages: A raw + full questions, B cleaned + full, C cleaned + lean, D raw + lean.
Pages: every saved page the team cited (found by the Eval page's matcher, in the scorer only) plus random other pages
(fixed seed, with English/Kannada twin pairs). The team's links go only to the scorer; the requests hold the fixed wording,
the questions and the page body. The key is read only from the environment variable GEMINI_API_KEY and never printed.
Without --go nothing is sent. Every reply is saved to <folder>/replies.jsonl at once; a re-run continues where it stopped.
"""

import argparse
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openpyxl import load_workbook  # noqa: E402

from asics_agent import decision_replay as dr  # noqa: E402
from asics_agent import eval_decision_replay as ev  # noqa: E402
from asics_agent import link_replay as lr  # noqa: E402
from asics_agent import parastatal_types as pt  # noqa: E402
from asics_agent.crawl import link_map  # noqa: E402
from asics_agent.gemini import GeminiKeyMissing  # noqa: E402
from asics_agent.gemini_decisions import (  # noqa: E402
    DEFAULT_MODEL,
    GeminiDecisions,
    Spend,
    price_per_million,
)

DEFAULT_RUN = ROOT / "outputs" / "_eval_runs" / "bengaluru_20261221-144402"


def agency_profiles(run: Path, city: str | None) -> dict[str, tuple]:
    """{agency id: (type code, raises revenue, does capital works)} from the Parastatals sheet (opened read only)."""
    folder = lr._folder(run, city)
    book = next(iter(sorted(folder.glob("*_Sources.xlsx"))))
    wb = load_workbook(book, read_only=True, data_only=True)
    try:
        name = next(n for n in wb.sheetnames if n.lower().startswith("parastatal"))
        rows = list(wb[name].iter_rows(values_only=True))
    finally:
        wb.close()
    head = [str(c or "").strip() for c in rows[0]]
    out = {}
    for r in rows[1:]:
        d = dict(zip(head, r, strict=False))
        pid = str(d.get("Parastatal ID") or "").strip()
        if pid:
            yes = lambda k, d=d: str(d.get(k) or "").strip().lower() == "yes"  # noqa: E731
            out[pid] = (
                pt.LABEL_CODES.get(str(d.get("Type") or "").strip(), pt.FALLBACK_TYPE),
                yes("Raises its own revenue?"),
                yes("Does capital works / builds infrastructure?"),
            )
    return out


def agency_names(run: Path, city: str | None) -> dict[str, str]:
    """{agency id: the name on the Parastatals sheet ('Parastatal Name')}, opened read only."""
    folder = lr._folder(run, city)
    book = next(iter(sorted(folder.glob("*_Sources.xlsx"))))
    wb = load_workbook(book, read_only=True, data_only=True)
    try:
        name = next(n for n in wb.sheetnames if n.lower().startswith("parastatal"))
        rows = list(wb[name].iter_rows(values_only=True))
    finally:
        wb.close()
    head = [str(c or "").strip() for c in rows[0]]
    out = {}
    for r in rows[1:]:
        d = dict(zip(head, r, strict=False))
        pid = str(d.get("Parastatal ID") or "").strip()
        if pid:
            out[pid] = str(d.get("Parastatal Name") or "").strip() or pid
    return out


def table(rows: list[dict]) -> str:
    if not rows:
        return "(none)\n"
    cols = list(rows[0])
    return "\n".join(["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols), *["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]]) + "\n"


def self_test(forbidden: list[str], canary: str, payloads: dict) -> str:
    """Free. Puts the canary in a question and then in the page body: the first must be refused, the second allowed."""
    class Fake:
        def decide(self, *a, **k):
            return "sent"

    g = dr.GuardedDecisions(Fake(), forbidden)
    q = {"Q": {"type": "noul", "instructions": f"see {canary}"}}
    try:
        g.decide("page", q)
        return "FAILED: the canary in a question was NOT refused"
    except dr.LeakError:
        pass
    ok = g.decide(f"a page that quotes {canary}", next(iter(payloads.values())).questions)
    return "ok: the canary in a question is refused; in the page body it is allowed" if ok == "sent" else "FAILED"


def report(city, cells, team, pages, sample, replies, twins, usd, notes, est_by_call=None, price=0.10) -> str:
    out = [f"# Decisions API replay: {city}", ""]
    variants = sorted({r.variant for r in replies})
    tcount = sum(1 for i in sample if i in team)
    out += [f"Pages: {len(sample)} ({tcount} hold a team link, {len(sample) - tcount} other). Spent: ${usd:.3f}.", ""]
    for v in variants:
        out += [f"## Variant {v}: team recall (rows P, columns C), pairs hit / pairs asked", ""]
        rows = []
        for p in ev.GRID:
            row = {"P": p}
            for c in ev.GRID:
                x = cells.get((v, p, c))
                row[f"C={c}"] = f"{x.pairs_hit}/{x.pairs_asked} ({x.recall:.0%})" if x else "-"
            rows.append(row)
        out += [table(rows), "Other pages that pass at least one question (noise, an upper bound), P (rows) x C:", ""]
        rows = []
        for p in ev.GRID:
            row = {"P": p}
            for c in ev.GRID:
                x = cells.get((v, p, c))
                row[f"C={c}"] = f"{x.other_pages_pass}/{x.other_pages} ({x.noise:.0%})" if x else "-"
            rows.append(row)
        out += [table(rows)]
    out += ["## Best recall under each noise ceiling (the share of OTHER pages that pass at least one question)", "",
            "Kept pages and assessor dollars are an ESTIMATE: the other-pages pass rate times 800 pages, at $0.027 per assessed page.", "",
            table(ev.ceiling_rows(cells, variants))]
    out += ["## Real tokens from Google's usage count against our estimate", ""]
    out += [table(ev.token_check(replies, est_by_call, pages, price)) if est_by_call else "(no estimate saved)\n"]
    out += ["## Team recall by kind of page, at P = C = 0.5, 0.7 and 0.9", ""]
    for t in (0.5, 0.7, 0.9):
        out += [f"P = C = {t}", "", table(ev.group_recall(replies, team, pages, t, t))]
    out += ["## English / Kannada twin pairs (P = 0.7, C = 0.7)", ""]
    tw = ev.twin_report(replies, twins, 0.7, 0.7)
    out += [table([{"Variant": v, **d} for v, d in tw.items()]) if tw else "No twin pair was in the sample.\n"]
    out += ["## Did cleaning lose a team page that raw kept? (at each cleaned variant's best cell under a 30% noise ceiling)", ""]
    rows = []
    for raw, clean, label in (("A", "B", "full questions"), ("D", "C", "lean questions")):
        if raw in variants and clean in variants:
            b = ev.best_at_ceiling(cells, clean, 0.30)
            if b:
                lost, gained = ev.cleaning_losses(cells, raw, clean, b.p, b.c)
                rows.append({"Compare": f"{raw} (raw) vs {clean} (cleaned), {label}", "At P, C": f"{b.p}, {b.c}",
                             "Raw kept, cleaned lost": len(lost), "Cleaned kept, raw lost": len(gained),
                             "Lost pages": "; ".join(sorted(lr.short_url(pages[i].url) for i in lost))[:300]})
    out += [table(rows)]
    out += ["## Notes", "", *[f"- {n}" for n in notes], ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, default=DEFAULT_RUN)
    ap.add_argument("--city", default="Bengaluru")
    ap.add_argument("--agency", action="append", default=[])
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--variants", default="ABCD")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--n-random", type=int, default=100, help="other pages per variant (twin pairs included)")
    ap.add_argument("--twin-pairs", type=int, default=10)
    ap.add_argument("--max-page-tokens", type=int, default=dr.MAX_PAGE_TOKENS)
    ap.add_argument("--max-usd", type=float, default=dr.HARD_STOP_USD, help=f"never above {dr.HARD_STOP_USD}")
    ap.add_argument("--go", action="store_true", help="make the paid calls (without it: a dry run)")
    ap.add_argument("--rescore", type=Path, help="a folder of an earlier run: score its replies.jsonl again, free")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--header", action="store_true",
                    help="put the agency name and the page title above the page text, as the live tool does (run 2)")
    ap.add_argument("--sample-from", type=Path, help="a folder of an earlier run: use exactly its sample of pages")
    args = ap.parse_args()
    max_usd = min(args.max_usd, dr.HARD_STOP_USD)
    if args.model != "gemini-decision-2":
        print("This replay uses gemini-decision-2 only (decision-1 clamps probabilities, thresholds would not carry over).")
        return 2
    out = args.rescore or args.out or Path(tempfile.gettempdir()) / "asics_decision_replay" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)

    ids = [a.id for a in link_map.agencies_of_run(args.run, args.city).todo if not args.agency or a.id in args.agency]
    profiles = agency_profiles(args.run, args.city)
    pages_list, notes = [], []
    for a in ids:
        got = dr.load_saved_pages(args.run, a, args.city, start_id=len(pages_list))
        pages_list += got
        notes.append(f"{a}: {len(got)} saved pages ({sum(p.kind == 'doc' for p in got)} documents, {sum(p.language == 'kn' for p in got)} Kannada)")
    pages = {p.id: p for p in pages_list}

    targets = ev.team_targets(args.city, ids)
    team = ev.team_page_map(pages_list, targets)
    forbidden, canary = ev.forbidden_strings(targets)
    sample = dr.choose_sample(pages_list, sorted(team), args.n_random, args.seed, args.twin_pairs)
    twins = [t for t in dr.twin_pairs(pages_list) if t[0] in sample and t[1] in sample]
    if args.sample_from:
        earlier = json.loads((args.sample_from / "run.json").read_text(encoding="utf-8"))
        sample = earlier["sample"]
        now = {str(i): pages[i].url for i in sample if i in pages}
        if now != earlier["urls"]:
            print(f"The pages of {args.sample_from} are not the same pages as now; nothing was done.")
            return 2
        notes.append(f"the sample is exactly the one of {args.sample_from.name} ({len(sample)} pages, same addresses)")
    names = agency_names(args.run, args.city) if args.header else None
    if names is not None:
        notes.append("input header on: the agency name and the page title are above the page text")
    qs = {a: dr.questions_for_agency(*profiles[a]) for a in ids}
    plans, payloads = dr.build_plan(pages, sample, qs, args.variants, args.max_page_tokens, names)
    est = dr.estimate_plan(plans, args.model)
    price = price_per_million(args.model)
    notes += [f"team links of these agencies: {len(targets)}; with saved text: {len(team)} pages",
              "questions asked per agency: " + ", ".join(f"{a} {len(q)}" for a, q in qs.items()),
              "question tokens per call, full / lean: " + ", ".join(f"{a} {payloads[(a, False)].tokens:,} / {payloads[(a, True)].tokens:,}" for a in ids),
              f"a page above {args.max_page_tokens:,} estimated tokens is cut to its first window (counted in 'cut')",
              f"tokens are our own estimate (4 characters per token, Kannada 1.5); price ${price} per million input tokens"]

    if args.rescore:
        replies = dr.load_replies(out / "replies.jsonl")
        run_info = json.loads((out / "run.json").read_text(encoding="utf-8"))
        sample = run_info["sample"]
        usd = run_info.get("usd", 0.0)
        names = agency_names(args.run, args.city) if run_info.get("header") else None
        plans, _ = dr.build_plan(pages, sample, qs, run_info["variants"], run_info.get("max_page_tokens", args.max_page_tokens), names)
        notes.append("rescored from the saved replies; no model call")
    else:
        rows = [{"Variant": v, "Calls": d["calls"], "Est. tokens": f"{d['tokens']:,}", "Est. USD": f"${d['usd']:.3f}", "Pages cut": d["cut"]}
                for v, d in est.items() if v != "total"]
        t = est["total"]
        rows.append({"Variant": "Total", "Calls": t["calls"], "Est. tokens": f"{t['tokens']:,}", "Est. USD": f"${t['usd']:.3f}", "Pages cut": t["cut"]})
        print(f"Sample: {len(sample)} pages = {sum(i in team for i in sample)} team pages + {sum(i not in team for i in sample)} other "
              f"({len(twins)} twin pairs), seed {args.seed}")
        print(table(rows))
        print(f"Price used: ${price} per million input tokens, gemini-decision-2. Hard stop ${max_usd:.2f}; estimate x{dr.SAFETY} is checked before each call.")
        print("Guard self-test:", self_test(forbidden, canary, payloads))
        for n in notes:
            print("-", n)
        run_info = {"model": args.model, "seed": args.seed, "sample": sample, "urls": {str(i): pages[i].url for i in sample},
                    "estimate": est, "price_per_million": price, "max_page_tokens": args.max_page_tokens, "max_usd": max_usd, "variants": args.variants, "header": bool(args.header)}
        if not args.go:
            (out / "run.json").write_text(json.dumps(run_info, indent=1, ensure_ascii=False), encoding="utf-8")
            print(f"Dry run only; nothing was sent. Saved {out / 'run.json'}")
            if est["total"]["usd"] > max_usd:
                print(f"NOTE: the estimate is above the ${max_usd:.2f} cap: the run would stop part-way (the order is page by page, all variants together).")
            return 0
        try:
            spend = Spend(max_usd)
            client = dr.GuardedDecisions(GeminiDecisions(args.model, budget=spend), forbidden)
        except GeminiKeyMissing as e:
            print(e)
            return 2
        res = dr.run_plan(client, plans, pages, payloads, spend, out / "replies.jsonl", progress=lambda m: print(m, flush=True), names=names)
        replies = res.replies
        usd = round(sum(r.usd for r in replies), 4)
        run_info.update(usd=usd, calls=spend.calls, stopped=res.stopped, errors=sum(1 for r in replies if r.error))
        (out / "run.json").write_text(json.dumps(run_info, indent=1, ensure_ascii=False), encoding="utf-8")
        if res.stopped:
            notes.append(f"STOPPED EARLY: {res.stopped}")
        if run_info["errors"]:
            notes.append(f"{run_info['errors']} calls failed (see replies.jsonl); they are left out of the scores")

    cells = ev.score(replies, team, sample)
    est_by_call = {(pl.variant, pl.page_id): pl.est_tokens for pl in plans}
    twins = [t for t in dr.twin_pairs(pages_list) if t[0] in sample and t[1] in sample]
    text = report(args.city, cells, team, pages, sample, replies, twins, usd, notes, est_by_call, price)
    (out / "report.md").write_text(text, encoding="utf-8")
    grid = [{"variant": k[0], "P": k[1], "C": k[2], "pairs_asked": x.pairs_asked, "pairs_hit": x.pairs_hit, "recall": round(x.recall, 4),
             "team_pages": x.team_pages, "team_pages_hit": x.team_pages_hit, "other_pages": x.other_pages,
             "other_pages_pass": x.other_pages_pass, "other_pairs_pass": x.other_pairs_pass} for k, x in sorted(cells.items())]
    (out / "grid.json").write_text(json.dumps(grid, indent=1), encoding="utf-8")
    print(text)
    print("Saved in", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
