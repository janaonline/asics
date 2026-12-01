"""Build data/eval_set.yaml: every answerable question that a person scored, with a dev/test split.

Read-only on the merged human files and the question bank (no model call). Answerable = the 52
questions that are not roll-up main questions (43 sub-questions plus the 9 main questions that have no
sub-questions). The split is stratified by (section, human score is 0 or not), deterministic (a fixed
seed), and alternates dev/test inside each stratum, so each half is balanced by section and by zeros.
Only the dev split may be used for tuning or for experiments. Also marks the 20 dev questions of the
spike (14 Bengaluru BWSSB/BMTC, 6 Bhubaneswar BDA/CRUT; a mix of zeros and points).

    uv run python scripts/build_eval_set.py [--out data/eval_set.yaml]
"""

import argparse
import collections
import hashlib
import re
from pathlib import Path

import yaml

from asics_agent.categories import category_settings, load_bank
from asics_agent.config import PROJECT_ROOT, get_settings
from asics_agent.scoring import compare_run as cr
from asics_agent.scoring.human_merge import apply_provenance

SEED = "asics-eval-2026-11"
CITIES = ("Bengaluru", "Bhubaneswar")
EXPERIMENT = {  # city -> (parastatals, how many)
    "Bengaluru": (("BWSSB", "BMTC"), 14),
    "Bhubaneswar": (("BDA", "CRUT"), 6),
}
# A link runs to the next space, ";", "," or quote. It may contain brackets ("12 of 1976 (E).pdf"): a ")"
# belongs to the link only when a "(" inside the link is still open, so "(see https://x.org/a)" loses its
# bracket. Full stops and similar marks at the end are punctuation, not part of the link.
URL = re.compile(r"https?://[^\s;,<>\"']+")


def extract_urls(text: str) -> list[str]:
    """The distinct links in a cell of the human scoring sheet, in order."""
    found = []
    for match in URL.findall(text or ""):
        url = match
        while url:
            if url[-1] in ".,;":
                url = url[:-1]
            elif url[-1] == ")" and url.count(")") > url.count("("):
                url = url[:-1]
            else:
                break
        found.append(url)
    return list(dict.fromkeys(found))


def context_for_changed() -> dict:
    from asics_agent.bank_status import context_for

    return context_for(category_settings(get_settings(), "parastatal")).changed_for("9d2acfb3")


def _rank(*parts) -> str:
    return hashlib.sha1("|".join([SEED, *map(str, parts)]).encode()).hexdigest()


def build() -> list[dict]:
    settings = category_settings(get_settings(), "parastatal")
    bank, _ = load_bank(settings)
    humans = cr.read_human(cr.human_files(settings))
    apply_provenance(humans, settings)
    ais = cr.read_human(cr.ai_files(settings), "AI")
    rows = []
    for name in CITIES:
        comp = cr.compare_city_files(
            settings,
            cr.find_city(settings, name),
            humans,
            human_paths=cr.human_files(settings),
            ai_reads=ais,
        )
        for r in comp.rows:
            q = bank.get(r.code)
            if r.human_score is None or q is None or q.is_rollup:
                continue
            rows.append(
                {
                    "city": name,
                    "parastatal": r.unit,
                    "question": r.code,
                    "section": r.section,
                    "question_text": q.text,
                    "max_score": q.max_score,
                    "human_score": r.human_score,
                    "human_zero": r.human_score == 0,
                    "human_sources": extract_urls(r.human_source),
                }
            )
    # stratified, alternating split
    strata = collections.defaultdict(list)
    for row in rows:
        strata[(row["section"], row["human_zero"])].append(row)
    for _, group in sorted(strata.items()):
        group.sort(key=lambda row: _rank(row["city"], row["parastatal"], row["question"]))
        for i, row in enumerate(group):
            row["split"] = "dev" if i % 2 == 0 else "test"
    # the 20 spike questions, from dev only: a balanced mix of zeros and points, spread over sections
    for city, (units, n) in EXPERIMENT.items():
        pool = [
            r
            for r in rows
            if r["city"] == city and r["parastatal"] in units and r["split"] == "dev"
        ]
        picked = []
        for zero in (True, False):
            sub = sorted(
                [r for r in pool if r["human_zero"] == zero],
                key=lambda r: (r["section"], _rank("exp", r["parastatal"], r["question"])),
            )
            by_section = collections.defaultdict(list)
            for r in sub:
                by_section[r["section"]].append(r)
            want, queue = n // 2, []
            while len(queue) < want and any(by_section.values()):
                for sec in sorted(by_section):
                    if by_section[sec] and len(queue) < want:
                        queue.append(by_section[sec].pop(0))
            picked += queue
        for r in picked:
            r["spike"] = True
    for r in rows:
        r.setdefault("spike", False)
    rows.sort(key=lambda r: (r["city"], r["parastatal"], r["section"], r["question"]))
    return rows


def annotate(rows: list[dict], changed: dict[str, list[str]]) -> list[dict]:
    """Add `methodology_changed` (true when the question changed in the current question bank, so a human
    score made before then answered an earlier version of it) and `change_kind` ("substantive": the
    methodology, Max Score, level or tag changed; "wording": only the wording, applicability, unit or
    evidence) to every row. Nothing else about a row changes: the rows and the dev/test split stay as they were."""
    from asics_agent.bank_status import is_substantive

    for r in rows:
        fields = changed.get(r["question"], [])
        r["methodology_changed"] = bool(fields)
        r["change_kind"] = (
            "" if not fields else ("substantive" if is_substantive(fields) else "wording")
        )
        r["changed_fields"] = ", ".join(fields)
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=PROJECT_ROOT / "data" / "eval_set.yaml")
    ap.add_argument(
        "--annotate-changes",
        action="store_true",
        help="only add the columns methodology_changed / change_kind to the existing file (rows and splits are kept)",
    )
    args = ap.parse_args(argv)
    if args.annotate_changes:
        from asics_agent.bank_status import context_for

        data = yaml.safe_load(args.out.read_text())
        header = "".join(
            line for line in args.out.read_text().splitlines(True) if line.startswith("#")
        )
        if "methodology_changed" not in header:
            header = header.replace(
                "(the 52 that are not roll-ups)",
                "(the 52 that were answerable when it was built; 56 now)",
            ) + (
                "# methodology_changed: the question changed in the 24 Nov 2026 question bank (change_kind:\n"
                "# substantive = methodology, Max Score, level or tag; wording = wording, applicability, unit or\n"
                "# evidence only), so a score a person gave earlier answered the earlier version. The eval report\n"
                "# shows its numbers with and without these rows. DPG 4a to 4e have no human score yet.\n"
            )
        ctx = context_for(category_settings(get_settings(), "parastatal"))
        # what changed since the bank the people's scores were made against (a version "#9d2acfb3")
        baseline = data.get("bank_baseline", "9d2acfb3")
        rows = annotate(data["rows"], ctx.changed_for(baseline))
        args.out.write_text(
            header
            + yaml.safe_dump(
                {"seed": data["seed"], "bank_baseline": baseline, "rows": rows},
                sort_keys=False,
                allow_unicode=True,
                width=110,
            )
        )
        n = sum(r["methodology_changed"] for r in rows)
        kinds = collections.Counter(r["change_kind"] for r in rows if r["change_kind"])
        print(
            f"{len(rows)} rows annotated: {n} on a question that changed {dict(kinds)}, {len(rows) - n} unchanged"
        )
        return 0
    rows = annotate(build(), context_for_changed())
    header = (
        "# Every answerable question (the 52 that are not roll-ups) that a person scored, in\n"
        "# Bengaluru and Bhubaneswar. split: dev (for tuning and experiments) or test (never tuned on).\n"
        "# spike: true marks the 20 dev questions used by the acquisition and reading spike.\n"
        "# methodology_changed: the question changed in the 24 Nov 2026 question bank (change_kind: substantive =\n"
        "# methodology, Max Score, level or tag; wording = wording, applicability, unit or evidence only), so a\n"
        "# score a person gave earlier answered the earlier version. The eval report shows numbers with and without them.\n"
        "# Built by scripts/build_eval_set.py (fixed seed). The human_sources are the links people cited;\n"
        "# the human links were added to the Citation Sheet for these two cities, so they are easier\n"
        "# than a new city.\n"
    )
    args.out.write_text(
        header
        + yaml.safe_dump(
            {"seed": SEED, "rows": rows}, sort_keys=False, allow_unicode=True, width=110
        )
    )
    c = collections.Counter
    print(f"{len(rows)} rows written to {args.out}")
    print("split:", dict(c(r["split"] for r in rows)))
    for split in ("dev", "test"):
        sub = [r for r in rows if r["split"] == split]
        print(
            f"  {split}: sections {dict(c(r['section'] for r in sub))} | zeros {sum(r['human_zero'] for r in sub)} of {len(sub)} | cities {dict(c(r['city'] for r in sub))}"
        )
    spike = [r for r in rows if r["spike"]]
    print(
        "spike questions:",
        len(spike),
        dict(c((r["city"], r["parastatal"]) for r in spike)),
        "| zeros",
        sum(r["human_zero"] for r in spike),
        "| sections",
        dict(c(r["section"] for r in spike)),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
