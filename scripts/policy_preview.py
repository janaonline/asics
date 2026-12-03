"""What would missing_required_source_policy do on the latest Step 2 answers? Free: no model call, nothing written.

    uv run python scripts/policy_preview.py                  # Bengaluru and Bhubaneswar
    uv run python scripts/policy_preview.py --out report.md  # also save the report

For every answer of the latest Step 2 workbook of each city that was left blank because the zero gate held it
back (a required document missing, a required source that did not open, or a scan hit), the gate is run again on
the city's Citation Sheet as it is now, under both policies:

  block    today's behaviour: no zero, the score stays blank.
  confirm  a zero is given, with a CONFIRM note, when every missing document is one the methodology does NOT
           name as the test; a document it names (a website question names the site crawl) or a required source
           that did not open still blocks it.

The report counts the rows `confirm` would change, with the people's scores (agree, or false zero), and breaks
down the rows that STAY blocked by what is missing, per city, with the people's scores (zero or points).
"""

import argparse
import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from asics_agent import source_requirements as sr  # noqa: E402
from asics_agent.categories import category_settings, load_bank  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.cutoff import rule_from  # noqa: E402
from asics_agent.scoring.phase2 import phase2_status  # noqa: E402
from asics_agent.sources_workbook import (  # noqa: E402
    read_sources_workbook,
    sources_path,
    workspace_for,
)
from asics_agent.workbook import canonical_header, is_scoring_sheet  # noqa: E402

CITIES = ("Bengaluru", "Bhubaneswar")
HELD = re.compile(r"Missing:|Zero not allowed|SOURCE DID NOT OPEN|Blocked:")
LABELS = {
    "SITECRAWL": "complete site crawl",
    "WEBPAGE": "complete site crawl",
    "CONSTITUTION": "constitution document",
    "RULES": "Rules",
    "ACT": "Act",
    "NOTIFICATION": "company documents (notification, Companies Act)",
    "GENERAL-LAW": "company documents (notification, Companies Act)",
}


def _squash(raw: str) -> str:
    return re.sub(r"[\s\-]", "", raw or "").upper()


def _category(decision) -> str:
    """What holds a zero back, in the team's words."""
    if decision.state in ("unreadable", "blocked_by_scan"):
        return "scan hit or a required source that did not open"
    first = decision.gate.missing[0] if decision.gate.missing else "?"
    return LABELS.get(first, f"other ({', '.join(decision.gate.missing) or '?'})")


_NONE = "no person's score"


def _people(score) -> str:
    return _NONE if score is None else ("zero" if float(score) == 0 else "points")


def preview(settings=None, cities=CITIES) -> dict:
    """{"rows": [...], "stay": Counter, "gives": [...]}: one entry per held row."""
    settings = settings or category_settings(get_settings(), "parastatal")
    bank, _ = load_bank(settings)
    code_of = {_squash(q.raw_id): q.id for q in bank.values()}
    human = {
        (r["city"], r["parastatal"], r["question"]): r["human_score"]
        for r in yaml.safe_load((ROOT / "data" / "eval_set.yaml").read_text())["rows"]
    }
    rule = rule_from(settings)
    rows = []
    for city in cities:
        slug = city.lower()
        ws = workspace_for(settings.outputs_dir, slug)
        paras, cites, _ = read_sources_workbook(sources_path(ws, slug), ws / "evidence")
        by_name = {p.id.casefold(): p for p in paras} | {p.name.casefold(): p for p in paras}
        answers = phase2_status(settings, slug).answers
        if answers is None:
            continue
        sheet = next(
            (
                w
                for w in load_workbook(answers, read_only=True, data_only=True).worksheets
                if is_scoring_sheet(w.title)
            ),
            None,
        )
        if sheet is None:
            continue
        it = sheet.iter_rows(values_only=True)
        col = {canonical_header(str(h or "")): i for i, h in enumerate(next(it))}
        for r in it:
            p = by_name.get(str(r[col["Parastatal"]] or "").casefold())
            code = code_of.get(_squash(str(r[col["Question ID"]] or "")))
            if p is None or code is None or r[col["Proposed Score"]] is not None:
                continue
            if not HELD.search(str(r[col["Notes"]] or "")):
                continue
            req = sr.required_for(code)
            if req is None or not req.has_zero_rule:
                continue
            sheet_rows = [c for c in cites if c.parastatal_id in (p.id, "All parastatals")]
            block = sr.decide_zero(req, p, sheet_rows, rule=rule, policy="block")
            confirm = sr.decide_zero(req, p, sheet_rows, rule=rule, policy="confirm")
            if block.allowed or block.state == "no_rule":
                continue
            rows.append(
                {
                    "city": city,
                    "agency": p.id,
                    "question": code,
                    "block": block.state,
                    "confirm": confirm.state,
                    "category": _category(confirm),
                    "missing": list(block.gate.missing),
                    "people": human.get((city, p.id, code)),
                }
            )
    return {
        "rows": rows,
        "gives": [r for r in rows if r["confirm"] == "allowed"],
        "stay": [r for r in rows if r["confirm"] != "allowed"],
    }


def report(result: dict) -> str:
    L = ["# missing_required_source_policy on the latest Step 2 answers\n"]
    rows, gives, stay = result["rows"], result["gives"], result["stay"]
    L.append(
        f"Rows left blank by the zero gate: **{len(rows)}**. `block` (today) keeps all {len(rows)} blank. "
        f"`confirm` would give a zero, with a CONFIRM note, on **{len(gives)}** and keep **{len(stay)}** blank.\n"
    )
    L.append("## Rows `confirm` would give a zero\n")
    L.append(
        "| City | Agency | Question | Missing (not the test) | Person's score | Result |\n|---|---|---|---|---|---|"
    )
    for r in gives:
        h = r["people"]
        verdict = (
            "no person's score"
            if h is None
            else ("agrees" if float(h) == 0 else "FALSE ZERO (person gave points)")
        )
        L.append(
            f"| {r['city']} | {r['agency']} | {r['question']} | {', '.join(r['missing'])} | {'' if h is None else f'{h:g}'} | {verdict} |"
        )
    agree = sum(1 for r in gives if r["people"] is not None and float(r["people"]) == 0)
    false = sum(1 for r in gives if r["people"] is not None and float(r["people"]) > 0)
    L.append(
        f"\nOf these: {agree} agree with a person's zero, {false} are false zeros, {sum(r['people'] is None for r in gives)} have no person's score.\n"
    )
    L.append("## Rows that stay blocked under `confirm`, by what is missing\n")
    for city in sorted({r["city"] for r in rows}):
        L.append(f"### {city}\n")
        cats = collections.defaultdict(collections.Counter)
        for r in stay:
            if r["city"] == city:
                cats[r["category"]][_people(r["people"])] += 1
        L.append(
            "| What holds it back | Rows | Person gave 0 | Person gave points | No person's score |\n|---|---|---|---|---|"
        )
        for cat, c in sorted(cats.items(), key=lambda kv: -sum(kv[1].values())):
            L.append(f"| {cat} | {sum(c.values())} | {c['zero']} | {c['points']} | {c[_NONE]} |")
        none = "no person's score"
        total = sum(sum(c.values()) for c in cats.values())
        L.append(
            f"| **All** | **{total}** | {sum(c['zero'] for c in cats.values())} | "
            f"{sum(c['points'] for c in cats.values())} | {sum(c[none] for c in cats.values())} |\n"
        )
    L.append(
        "Reading it: the people's zero where the gate holds the AI back is what the team wants the AI to reach; "
        "the people's points where it holds it back are the false zeros the gate prevents. `confirm` helps only "
        "where the methodology does not name the missing document as the test.\n"
    )
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--out", type=Path, help="also write the report here")
    args = ap.parse_args(argv)
    text = report(preview())
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
