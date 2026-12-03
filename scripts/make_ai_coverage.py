"""Rebuild docs/AI_COVERAGE.csv: one row per scored question, saying how the AI fills its template sheet.

    uv run python scripts/make_ai_coverage.py            # rewrite the file
    uv run python scripts/make_ai_coverage.py --check    # print what would change, write nothing

Everything that follows from the templates and the methodology is read again (the sheet, the Max Score, the
input columns and their allowed values, the allowed scores `score_levels`, the methodology text); what a person
decided (`ai_coverage` and its `reason` for the questions that already had a row) is kept. A new question gets
the typed-points row, and one whose methodology levels do not fit its Max Score (a scale mismatch) is marked
"AI fills some". No model call.
"""

import argparse
import csv
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openpyxl import load_workbook  # noqa: E402

from asics_agent.categories import category_settings  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.scoring.score_levels import scale_for, score_levels  # noqa: E402
from asics_agent.scoring.template_import import read_structures  # noqa: E402

CSV = ROOT / "docs" / "AI_COVERAGE.csv"
TYPED = "typed points (score 0 to Max) + evidence"


def build() -> tuple[list[str], list[dict]]:
    settings = category_settings(get_settings(), "parastatal")
    old_rows = list(csv.DictReader(CSV.open(encoding="utf-8")))
    fields = list(old_rows[0])
    old = {r["question_code"]: r for r in old_rows}
    sample = next(
        r
        for r in old_rows
        if r["score_kind"] == "typed points" and r["ai_coverage"] == "AI fills all"
    )
    out = []
    for path in sorted(Path(t) for t in settings.scoring_templates):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            specs = read_structures(load_workbook(path))
        for code, s in specs.items():
            row = dict(old.get(code) or {**sample, "question_code": code})
            row.update(
                template=path.name,
                sheet=s.sheet,
                max_score="" if s.max_score is None else f"{s.max_score:g}",
                detailed_methodology=s.details.get("Detailed Methodology", ""),
            )
            if s.inputs:
                row["input_headers"] = " | ".join(i.header for i in s.inputs)
                row["allowed_options"] = " | ".join(
                    f"{i.header}: {'/'.join(i.options)}" for i in s.inputs if i.options
                )
                row["inputs_needed_for_score"] = " | ".join(
                    s.columns[c].header for c in s.required_inputs
                )
            typed = not (s.score_is_formula or s.inputs) and s.max_score is not None
            if typed:
                rule = score_levels(
                    row["detailed_methodology"], s.max_score, scale_for(settings, code)
                )
                row["score_levels"] = rule.describe()
                if rule.mismatch:
                    row["ai_coverage"] = "AI fills some"
                    row["reason"] = (
                        f"typed points + evidence; scale mismatch: the methodology lists "
                        f"{' / '.join(f'{v:g}' for v in sorted(rule.listed, reverse=True))} but the Max Score is "
                        f"{s.max_score:g}, so only {rule.allowed_text(' / ')} can be given (setting "
                        "scale_levels_to_max is off); any other score is left for a person"
                    )
                elif row.get("reason", "").startswith("typed points"):
                    row["reason"] = TYPED
                    row["ai_coverage"] = "AI fills all"
            out.append(row)
    return fields, out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    fields, rows = build()
    before = {r["question_code"]: r for r in csv.DictReader(CSV.open(encoding="utf-8"))}
    now = {r["question_code"]: r for r in rows}
    print(
        f"{len(rows)} rows (before: {len(before)}); added {sorted(set(now) - set(before))}; "
        f"removed {sorted(set(before) - set(now))}"
    )
    changed = [c for c in now if c in before and now[c] != before[c]]
    print(f"{len(changed)} existing row(s) changed: {', '.join(changed[:30])}")
    if args.check:
        return 0
    with CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {CSV.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
