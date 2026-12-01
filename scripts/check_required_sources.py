"""Free checks on data/question_source_requirements.yaml after the question bank changes. No model call.

    uv run python scripts/check_required_sources.py                 # the two checks, print only
    uv run python scripts/check_required_sources.py --sync          # first bring the table up to date
    uv run python scripts/check_required_sources.py --sync --dry-run

--sync makes the table follow the bank (text only; the requirement groups of existing rows are kept):
  * a question the bank no longer scores directly (a roll-up now) loses its row;
  * a new scored question gets a draft row, its groups taken from its "Check ..." sentence and its
    Evidence cell, and marked needs_decision;
  * every row's `check` and `evidence` text is copied from the bank again.

Check 1, DERIVE TWICE. Each row's required tags are worked out two independent ways: from the "Check ..."
sentence and from the Evidence cell. The table's groups must contain the UNION of the two (the rule from
docs/REQUIRED_SOURCES_DECISIONS.md: when unsure, ask for more). The deriver is first tried on the rows that
already stored their two passes (pass1_check, pass2_evidence): how often it reproduces them shows how far
it can be trusted on the new rows.

Check 2, BACKTEST. For every score of 0 a person gave in Bengaluru and Bhubaneswar (data/eval_set.yaml), the
gate is run on that agency's Citation Sheet as it is now, with the table before this update (git HEAD) and
the table now: how many zeros the gate would allow, and why the others are held back.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent import source_requirements as sr  # noqa: E402
from asics_agent.categories import category_settings, load_bank  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.sources_workbook import (  # noqa: E402
    read_sources_workbook,
    sources_path,
    workspace_for,
)

TABLE = ROOT / "data" / "question_source_requirements.yaml"
OTHER_ACTS = re.compile(
    r"municipal act|town and country planning act|t&cp[^.;]*act|planning act|companies act|"
    r"road transport corporation act|motor vehicles act",
    re.I,
)


# -- the deriver: required tags from a piece of text ---------------------------------------------------
def derive(text: str, *, evidence: bool = False) -> set[str]:
    """The source tags a sentence asks for. Deliberately plain keyword rules, no model."""
    t = re.sub(r"\s+", " ", text or "")
    low = t.lower()
    tags: set[str] = set()
    without_other = OTHER_ACTS.sub(" ", t)
    if re.search(r"\b(parastatal act|enabling act|relevant act|act|acts)\b", without_other, re.I):
        tags.add("LEGAL_BASE")
    if re.search(r"\bact\b[^.;]{0,60}\brules?\b|act/rules|\brules and\b|\bAct, rules", t, re.I):
        tags.add("RULES")
    if re.search(r"town and country planning|t&cp|planning act", low):
        tags.add("TCP")
    if "municipal act" in low:
        tags.add("ULG-LAW")
    if re.search(r"website|web site|\bportal\b", low):
        tags.add("WEB")
    if re.search(r"annual budget|budget document|\bbudget\b", low) and not low.startswith(
        "check the relevant parastatal act"
    ):
        tags.add("BUDGET")
    if re.search(r"annual report", low) and "WEB" not in tags:
        tags.add("AR")
    if re.search(r"financial statements|accounts", low) and "WEB" not in tags:
        tags.add("ACCOUNTS")
    if (
        re.search(
            r"master plan|sectoral plan|planning document|plan-making|plan document|current .{0,40}plan",
            low,
        )
        and "LEGAL_BASE" not in tags
    ):
        tags.add("PLANS")
    if re.search(r"tariff|fare ", low):
        tags.add("TARIFF")
    if re.search(r"chief executive.{0,40}(appoint|transfer)|appointments and transfers", low):
        tags.add("CE-APPT")
    if re.search(r"board member list|board list", low):
        tags.add("BOARD-LIST")
    if re.search(r"minutes", low) and evidence:
        tags.add("MINUTES")
    if re.search(r"staff|establishment schedule|staffing", low):
        tags.add("STAFF")
    if (
        re.match(r"\s*check the (relevant )?(parastatal |enabling )?act\b", low)
        and "website" not in low
    ):
        # "Check the relevant Parastatal Act for provisions requiring that the annual report is published":
        # the annual report is what the Act is about, not a document that has to be in the sheet
        tags -= {"BUDGET", "AR", "ACCOUNTS", "PLANS", "TARIFF", "STAFF", "MINUTES"}
    return tags


def _agreement(rows: list[dict]) -> tuple[int, int, list[str]]:
    """How many stored passes the deriver reproduces exactly."""
    same = total = 0
    off = []
    for r in rows:
        for key, text, ev in (
            ("pass1_check", r["check"], False),
            ("pass2_evidence", r["evidence"], True),
        ):
            if key not in r:
                continue
            total += 1
            got, stored = derive(text, evidence=ev), set(r[key])
            if got == stored:
                same += 1
            else:
                off.append(f"{r['code']} {key}: derived {sorted(got)} vs stored {sorted(stored)}")
    return same, total, off


# -- the table -------------------------------------------------------------------------------------------
def load_table(path: Path = TABLE) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def zero_sentences(methodology: str) -> list[str]:
    out = []
    for line in (methodology or "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if re.match(r"^(score\s*)?0\b", line, re.I) or re.match(r"^score 0", line, re.I):
            out.append(line)
    return out


def _block(code: str, text: str) -> str:
    """The text of one row of the table file (from "  - code: X" to the next row)."""
    m = re.search(rf"(?m)^  - code: {re.escape(code)}\n(?:(?!  - code: ).*\n?)*", text)
    return m.group(0) if m else ""


def _scalar(key: str, value: str) -> str:
    dumped = yaml.safe_dump({key: value}, allow_unicode=True, width=118, default_flow_style=False)
    return "".join("    " + line + "\n" for line in dumped.splitlines())


def _replace_scalar(block: str, key: str, value: str) -> str:
    pattern = re.compile(rf"(?m)^    {key}:.*\n(?:      .*\n)*")
    return pattern.sub(lambda m: _scalar(key, value), block, count=1)


def new_row_text(q, level: str) -> str:
    """A draft row for a question the table does not have yet."""
    check = sr.check_line(q)
    t1, t2 = derive(check), derive(q.evidence_requirement, evidence=True)
    groups = [["LEGAL_BASE" if g == "LEGAL_BASE" else g] for g in sorted(t1 | t2)]
    zeros = zero_sentences(q.methodology)
    words = re.findall(r"published? (?:the )?([a-z\- ]+?) (?:is|are) to be", check.lower())
    topic = words[0].replace("the ", "") if words else q.text.split(">:<")[-1].strip().lower()
    scan = (
        f"{topic.replace(' ', '.')}|{q.text.strip().lower().replace(' ', '.')}, "
        "publish|publication|open.data|machine.readable|accessible format|disclos"
    )
    dumped = yaml.safe_dump(
        {
            "code": q.id,
            "level": q.assessment_level or "",
            "zero_kind": "absence",
            "requires": groups,
            "check": check,
            "evidence": q.evidence_requirement or "",
            "zero_sentences": zeros,
            "scan": [scan],
            "review_status": "draft",
            "needs_decision": True,
            "why": (
                f"New question (24 Nov 2026 methodology). Check sentence gives {sorted(t1)}, Evidence gives "
                f"{sorted(t2)}; the union is used. The Max Score ({q.max_score:g}) differs from the levels the "
                "methodology lists (5 / 2.5 / 0): see docs/REQUIRED_SOURCES_DECISIONS.md."
                if q.id.startswith("DPG 4")
                else f"New question. Check sentence gives {sorted(t1)}, Evidence gives {sorted(t2)}; the union is used."
            ),
            "note": "",
            "pass1_check": sorted(t1),
            "pass2_evidence": sorted(t2),
        },
        sort_keys=False,
        allow_unicode=True,
        width=118,
    )
    lines = dumped.splitlines()
    return "  - " + lines[0] + "\n" + "".join("    " + ln + "\n" for ln in lines[1:])


def sync(write: bool) -> list[str]:
    """Bring the table's text up to date with the bank. Returns what was (or would be) done."""
    settings = category_settings(get_settings(), "parastatal")
    bank, _ = load_bank(settings)
    text = TABLE.read_text(encoding="utf-8")
    rows = {r["code"]: r for r in load_table()["questions"]}
    done = []
    scored = {q.id: q for q in bank.values() if not q.is_rollup}
    # roll-ups lose their row
    for code in list(rows):
        if code not in scored:
            block = _block(code, text)
            text = text.replace(block, "", 1)
            done.append(
                f"{code}: row removed (it is a roll-up in the bank now, not scored directly)"
            )
    # text follows the bank
    for code, q in scored.items():
        if code in rows and code in {r["code"] for r in load_table()["questions"]}:
            block = _block(code, text)
            new = block
            check, evidence = sr.check_line(q) or rows[code]["check"], q.evidence_requirement or ""
            if re.sub(r"\s+", " ", check) != re.sub(r"\s+", " ", rows[code]["check"]):
                new = _replace_scalar(new, "check", check)
                done.append(f"{code}: check sentence refreshed from the bank")
            if re.sub(r"\s+", " ", evidence) != re.sub(r"\s+", " ", rows[code]["evidence"] or ""):
                new = _replace_scalar(new, "evidence", evidence)
                done.append(f"{code}: evidence refreshed from the bank")
                p1, p2 = derive(check), derive(evidence, evidence=True)
                new = re.sub(
                    r"(?m)^    pass2_evidence:.*\n",
                    f"    pass2_evidence: {sorted(p2)}\n".replace("'", ""),
                    new,
                )
                new = _replace_scalar(
                    new,
                    "why",
                    f"Check sentence gives {sorted(p1)}, Evidence gives {sorted(p2)}; the union is used",
                )
                if p1 != p2:
                    new = re.sub(r"(?m)^    needs_decision:.*\n", "    needs_decision: true\n", new)
            if new != block:
                text = text.replace(block, new, 1)
    # new questions
    anchor = None
    for code, q in scored.items():
        if code not in rows:
            row = new_row_text(q, q.assessment_level or "")
            # keep section order: after the last row of the same section that is already there
            siblings = [
                c
                for c in scored
                if c.split(" ")[0] == code.split(" ")[0] and c in rows and c < code
            ]
            anchor = _block(siblings[-1], text) if siblings else None
            text = (
                text.replace(anchor, anchor + row, 1) if anchor else text.rstrip("\n") + "\n" + row
            )
            rows[code] = {"code": code}
            done.append(f"{code}: draft row added (needs_decision)")
    text = re.sub(
        r"One row per scored question \(\d+\)", f"One row per scored question ({len(scored)})", text
    )
    if write and done:
        TABLE.write_text(text, encoding="utf-8")
    return done


# -- check 1 ---------------------------------------------------------------------------------------------
def derive_twice() -> list[str]:
    rows = load_table()["questions"]
    same, total, off = _agreement(
        [
            r
            for r in rows
            if "pass1_check" in r
            and r["code"] not in {"DPG 4a", "DPG 4b", "DPG 4c", "DPG 4d", "DPG 4e"}
        ]
    )
    out = [
        f"Deriver against the {total} stored passes: reproduces {same} exactly ({same / total:.0%})."
    ]
    looser, checked = [], 0
    for r in rows:
        union = derive(r["check"]) | derive(r["evidence"] or "", evidence=True)
        have = {t for g in r["requires"] for t in g}
        if r["requires"] and "WEB" in union and "WEBPAGE" in have:
            have.add("WEB")
        if r["requires"] or union:
            checked += 1
            missing = union - have - {"STAFF", "MINUTES"}
            if missing and r.get("zero_kind") != "none":
                looser.append(
                    f"{r['code']}: table groups lack {sorted(missing)} (derived {sorted(union)}, table {sorted(have)})"
                )
    out.append(
        f"Union rule: of {checked} rows, {len(looser)} have groups looser than the union of the two derivations."
    )
    out += [f"  - {x}" for x in looser]
    out.append(
        f"  ({len(off)} stored pass(es) the deriver does not reproduce, listed below; these show its limits)"
    )
    out += [f"  . {x}" for x in off[:12]]
    return out


# -- check 2 ---------------------------------------------------------------------------------------------
def backtest() -> list[str]:
    settings = category_settings(get_settings(), "parastatal")
    eval_rows = yaml.safe_load((ROOT / "data" / "eval_set.yaml").read_text())["rows"]
    zeros = [r for r in eval_rows if r["human_zero"]]
    new_table = sr.load()
    with tempfile.TemporaryDirectory() as tmp:
        old_path = Path(tmp) / "old.yaml"
        old = subprocess.run(
            ["git", "show", "HEAD:data/question_source_requirements.yaml"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        old_path.write_text(old.stdout)
        old_table = sr.load(old_path) if old.stdout else None
    cities = {}
    for name in ("Bengaluru", "Bhubaneswar"):
        ws = workspace_for(settings.outputs_dir, name)
        path = sources_path(ws, name)
        if path.exists():
            paras, sources, _ = read_sources_workbook(path, ws / "evidence")
            cities[name] = ({p.id: p for p in paras}, sources)
    counts = {"now": Counter(), "before": Counter()}
    for r in zeros:
        paras, sources = cities.get(r["city"], ({}, []))
        p = paras.get(r["parastatal"])
        if p is None:
            continue
        rows = [s for s in sources if s.parastatal_id in (p.id, "All parastatals")]
        for label, table in (("before", old_table), ("now", new_table)):
            if table is None:
                continue
            req = sr.required_for(r["question"], table)
            if req is None:
                counts[label]["no row in the table"] += 1
                continue
            counts[label][sr.decide_zero(req, p, rows, table=table).state] += 1
    out = [f"Human zeros in the eval set: {len(zeros)}; gate decision on today's Citation Sheets:"]
    for label in ("before", "now"):
        c = counts[label]
        out.append(
            f"  table {label}: "
            + ", ".join(f"{k} {v}" for k, v in sorted(c.items()))
            + f" (total {sum(c.values())})"
        )
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--sync", action="store_true", help="bring the table's text up to date first")
    ap.add_argument("--dry-run", action="store_true", help="with --sync: print, do not write")
    args = ap.parse_args(argv)
    if args.sync:
        print("== Sync the table with the bank" + (" (dry run)" if args.dry_run else ""))
        for line in sync(write=not args.dry_run):
            print(f"  - {line}")
    print("\n== Check 1: derive twice")
    for line in derive_twice():
        print(line)
    print("\n== Check 2: backtest on the people's zeros")
    for line in backtest():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
