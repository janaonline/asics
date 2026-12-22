"""Compare two saved decision replays on variant D (raw page + lean questions), free: no key, no call, no model.

    uv run python scripts/decision_compare.py --a $HOME/asics_decision_replay/run1 --b $HOME/asics_decision_replay/run2

Run 1 was the first test (the page text alone). Run 2 is the same 132 pages with the agency name and the page title above
the text, as the live tool sends it. For P = C = 0.5, 0.7 and 0.9 it prints: the team pairs hit, the team pages hit, the
other pages that pass, and the team pages gained or lost in run 2. Writes compare.md next to run 2.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from asics_agent import decision_replay as dr  # noqa: E402
from asics_agent import eval_decision_replay as ev  # noqa: E402
from asics_agent.crawl import link_map  # noqa: E402

DEFAULT_RUN = ROOT / "outputs" / "_eval_runs" / "bengaluru_20261221-144402"
LEVELS = (0.5, 0.7, 0.9)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", type=Path, required=True, help="the first run's folder (run1)")
    ap.add_argument("--b", type=Path, required=True, help="the second run's folder (run2)")
    ap.add_argument("--run", type=Path, default=DEFAULT_RUN)
    ap.add_argument("--city", default="Bengaluru")
    ap.add_argument("--variant", default="D")
    args = ap.parse_args()
    a_info = json.loads((args.a / "run.json").read_text(encoding="utf-8"))
    b_info = json.loads((args.b / "run.json").read_text(encoding="utf-8"))
    if a_info["sample"] != b_info["sample"]:
        print("The two runs did not use the same pages; the comparison would not be fair.")
        return 2

    ids = [a.id for a in link_map.agencies_of_run(args.run, args.city).todo]
    pages_list = []
    for a in ids:
        pages_list += dr.load_saved_pages(args.run, a, args.city, start_id=len(pages_list))
    pages = {p.id: p for p in pages_list}
    team = ev.team_page_map(pages_list, ev.team_targets(args.city, ids))
    sample = a_info["sample"]
    reps = {n: [r for r in dr.load_replies(d / "replies.jsonl") if r.variant == args.variant] for n, d in (("run1", args.a), ("run2", args.b))}
    cells = {n: ev.score(r, team, sample) for n, r in reps.items()}

    lines = [f"# Run 1 against run 2, variant {args.variant}", "", f"Same {len(sample)} pages. Run 2 adds the agency name and the page title.", "",
             "| P = C | Team pairs hit, run 1 | run 2 | Team pages hit, run 1 | run 2 | Other pages passing, run 1 | run 2 |", "|---|---|---|---|---|---|---|"]
    gained_lost = []
    for lv in LEVELS:
        c1, c2 = cells["run1"][(args.variant, lv, lv)], cells["run2"][(args.variant, lv, lv)]
        lines.append(f"| {lv} | {c1.pairs_hit} of {c1.pairs_asked} ({c1.recall:.0%}) | {c2.pairs_hit} of {c2.pairs_asked} ({c2.recall:.0%}) | "
                     f"{c1.team_pages_hit} of {c1.team_pages} | {c2.team_pages_hit} of {c2.team_pages} | {c1.other_pages_pass} of {c1.other_pages} | {c2.other_pages_pass} of {c2.other_pages} |")
        gained = sorted(c2.hit_page_ids - c1.hit_page_ids)
        lost = sorted(c1.hit_page_ids - c2.hit_page_ids)
        gained_lost.append((lv, gained, lost))
    lines += ["", "## Team pages that changed (a page counts as hit when any question the team cited it for passes)", ""]
    for lv, gained, lost in gained_lost:
        lines.append(f"- P = C = {lv}: gained {len(gained)}, lost {len(lost)}")
        lines += [f"  - gained: {pages[i].url}" for i in gained] + [f"  - lost: {pages[i].url}" for i in lost]
    lines += ["", "Read it like this: more team pairs hit with about the same other pages passing means the header helps. "
              "If the team pairs hit go down or the other pages passing go up, leave the header out."]
    text = "\n".join(lines)
    (args.b / "compare.md").write_text(text, encoding="utf-8")
    print(text)
    print("Saved", args.b / "compare.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
