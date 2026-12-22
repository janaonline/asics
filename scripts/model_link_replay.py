"""Offline replay of MODEL-led link choosing on a saved run (no portal run, no page fetch).

For each agency of a saved run it takes the full link map (crawl/<id>.map.json, from scripts/crawl_link_map.py) when
it exists, else the saved crawl database, asks a Gemini model which pages it would open for each question, and scores
the answer against the links the team cited. The team's links go ONLY to the scorer, never into any prompt.

    uv run python scripts/model_link_replay.py --coverage-only        # free: how many team links are in the links used
    uv run python scripts/model_link_replay.py --dry-run              # free: prompt sizes and the cost estimate
    GEMINI_API_KEY=... uv run python scripts/model_link_replay.py     # the real replay (a paid call; $2 hard stop)
    uv run python scripts/model_link_replay.py --rescore <out>/picks.json   # score saved picks again, free

The key is read only from the environment variable GEMINI_API_KEY and is never printed, logged or stored.
Results go to --out (default scratch/link_replay/<time>): report.md, report.json, picks.json, run.json.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent import eval_link_replay as ev  # noqa: E402
from asics_agent import link_replay as lr  # noqa: E402
from asics_agent.categories import load_bank  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.crawl import decide, link_map  # noqa: E402
from asics_agent.gemini import DEFAULT_MODEL, Budget, BudgetExceeded, Gemini, GeminiError, GeminiKeyMissing  # noqa: E402
from asics_agent.link_replay import guard_token  # noqa: E402
from asics_agent.usage import METER, PRICES  # noqa: E402

DEFAULT_RUN = ROOT / "outputs" / "_eval_runs" / "bengaluru_20261221-144402"


def price_of(model: str) -> tuple[float, float]:
    inp, out, _ = next(p for m, p in PRICES.items() if model.startswith(m))
    return inp, out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, default=DEFAULT_RUN)
    ap.add_argument("--city")
    ap.add_argument("--agency", action="append", default=[])
    ap.add_argument("--source", choices=["auto", "map", "db"], default="auto", help="auto = the full map when it exists")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-picks", type=int, default=lr.MAX_PICKS)
    ap.add_argument("--max-usd", type=float, default=lr.HARD_STOP_USD, help=f"never above {lr.HARD_STOP_USD}")
    ap.add_argument("--questions", type=int, help="only the first N questions (a small test)")
    ap.add_argument("--coverage-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rescore", type=Path, help="a picks.json of an earlier replay")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    max_usd = min(args.max_usd, lr.HARD_STOP_USD)

    ids = [a.id for a in link_map.agencies_of_run(args.run, args.city).todo]
    ids = [i for i in ids if not args.agency or i in args.agency]
    sites, notes = {}, []
    for i in ids:
        try:
            sites[i] = lr.load_links(args.run, i, args.city, args.source)
        except (FileNotFoundError, ValueError) as e:
            notes.append(f"{i}: skipped ({e})")
    if not sites:
        print("No agency to replay.", *notes, sep="\n")
        return 1
    city = args.city or lr._folder(args.run, args.city).name
    golden = ev.golden_links(args.run, city, sites)
    for s in sites.values():
        notes.append(f"{s.agency}: {len(s.links)} links from the {s.source} ({s.note})")
    out = args.out or ROOT / "scratch" / "link_replay" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)

    picks: dict = {}
    record: dict = {"model": args.model, "max_usd": max_usd, "sources": {k: v.source for k, v in sites.items()}}
    questions = decide.questions_from_bank(load_bank(get_settings())[0])
    if args.questions:
        questions = questions[: args.questions]

    if args.rescore:
        picks = lr.picks_from_json(json.loads(args.rescore.read_text(encoding="utf-8")))
        notes.append(f"picks read from {args.rescore}; no model call")
    elif args.dry_run or not args.coverage_only:
        inp, outp = price_of(args.model)
        est_in = est_out = 0
        for s in sites.values():
            dec = [lr.decode_prompt(s.links[i : i + lr.CHUNK]) for i in range(0, len(s.links), lr.CHUNK)]
            fake = lr.merge_decoded([{"groups": [{"name": "All", "about": "", "ids": [r.id for r in s.links]}]}], s.links)
            pk = lr.pick_prompt(questions[0], s.links, fake, args.max_picks)
            tin = sum(map(lr.estimate_tokens, dec)) + lr.estimate_tokens(pk) * len(questions)
            tout = 2500 * len(dec) + 400 * len(questions)
            est_in, est_out = est_in + tin, est_out + tout
            print(f"[estimate] {s.agency}: {len(dec)} decode call(s), {len(questions)} question calls, ~{tin:,} tokens in, ~{tout:,} out")
        usd = (est_in * inp + est_out * outp) / 1e6
        print(f"[estimate] total about ${usd:.2f} at ${inp}/${outp} per million tokens (an estimate; the cap is ${max_usd:.2f})")
        record["estimate_usd"] = round(usd, 3)
        if not args.dry_run:
            try:
                budget = Budget(max_usd)
                # the guard: no team link that is NOT in the links used may appear in a prompt (they could only have come from the scorer's data)
                forbidden = [guard_token(g.url) for gs in golden.values() for g in gs if g.link_id is None]
                model = lr.GuardedModel(Gemini(args.model, budget=budget), forbidden)
            except GeminiKeyMissing as e:
                print(e)
                return 2
            for s in sites.values():
                try:
                    picks[s.agency] = lr.run_agency(model, s, questions, max_picks=args.max_picks, progress=lambda m: print(m, flush=True))
                except BudgetExceeded as e:
                    notes.append(f"{s.agency}: stopped before choosing: {e}")
                except GeminiError as e:
                    notes.append(f"{s.agency}: {e}")
            record.update(usd=round(budget.spent, 4), calls=budget.calls, usage=METER.lines())
            for p in picks.values():
                p.usd, p.calls = round(budget.spent, 4), budget.calls
                if p.skipped_for_budget:
                    notes.append(f"{p.agency}: {len(p.skipped_for_budget)} questions not asked: the budget was spent")
                if p.failed:
                    notes.append(f"{p.agency}: {len(p.failed)} questions failed: {sorted(p.failed.values())[:1]}")
                if p.dropped_ids:
                    notes.append(f"{p.agency}: {p.dropped_ids} ids the model gave were not in the map and were dropped")
            (out / "picks.json").write_text(json.dumps(lr.picks_to_json(picks), indent=1, ensure_ascii=False), encoding="utf-8")

    scores = [ev.score_agency(sites[i], golden.get(i, []), picks.get(i)) for i in sites]
    tables = {"The team's links by state (free)": ev.coverage_table(scores)}
    if picks:
        tables["The model's picks against the team's links"] = ev.result_table(scores, picks)
    notes += [
        "Team links = the Eval page's distinct links (city, agency, address). 'found' = usable in the run's Citation Sheet; 'queued' = seen and never opened by the old crawl.",
        "Slug tolerant (evaluation only): the same page with the slug in another case, spaces for hyphens, %20, or a trailing /en (eval_view.tolerant_key). Shown in its own columns; the exact columns never change.",
        "Rules = the current link rules, scored alone; 'top-K' takes the same number of pages the model picked.",
        "The team's links were read only by the scorer. The prompts hold only the links of the site and the questions.",
    ]
    text = ev.markdown(f"Link replay: {city}", tables, notes)
    (out / "report.md").write_text(text, encoding="utf-8")
    record["tables"] = tables
    (out / "report.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    print(text)
    print("Saved in", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
