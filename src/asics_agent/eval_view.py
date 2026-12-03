"""The numbers of scripts/eval_report.py as plain tables, for the portal's Eval page (no Excel, no terminal).

Free: no model call, no web access. It reads the eval set, the Sources workbooks, the Step 2 answers workbooks
and the AI scoring workbooks that already exist, and gives, for a STRICT run and a DRAFT run side by side:
coverage, agreement, false zeros, the share a person must check and the average error, by confidence label,
city, section and step.

A run's mode is read from its run_summary.json ("answer_mode"); a run without the key is strict (it was made
before draft mode existed). The Step 3 side of the strict run comes from a saved copy of the AI scoring files in
scoring/<year>/ai/history/ (the files of one run share a time stamp).

The script lives in scripts/, so it is loaded by path (as the tests do).
"""

import importlib.util
import json
import re
from pathlib import Path

from asics_agent import draft_eval
from asics_agent import draft_mode as dm
from asics_agent.config import PROJECT_ROOT

STRICT, DRAFT = dm.STRICT, dm.DRAFT


def load_script():
    spec = importlib.util.spec_from_file_location(
        "eval_report", PROJECT_ROOT / "scripts" / "eval_report.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_mode(answers_dir: Path) -> str:
    """strict or draft, from the run's run_summary.json (no key: strict)."""
    try:
        data = json.loads((Path(answers_dir) / "run_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return STRICT
    return DRAFT if str(data.get("answer_mode", "")).lower() == DRAFT else STRICT


def answers_runs(outputs_dir: Path, city_name: str) -> list[dict]:
    """The city's Step 2 runs, newest first: {"id", "dir", "workbook", "mode"}."""
    folder = Path(outputs_dir) / "cities" / city_name / "answers"
    out = []
    for d in sorted(folder.glob("*"), reverse=True) if folder.exists() else []:
        books = sorted(d.glob("*.xlsx"))
        if books:
            out.append({"id": d.name, "dir": d, "workbook": books[0], "mode": run_mode(d)})
    return out


def history_sets(scoring_dir: Path, scoring_code: str) -> dict[str, list[Path]]:
    """{time stamp: the AI scoring files saved with it} from scoring/<year>/ai/history/ (newest first)."""
    folder = Path(scoring_dir) / "ai" / "history"
    stamps: dict[str, list[Path]] = {}
    for p in sorted(folder.glob(f"{scoring_code}_*_AI_*.xlsx")) if folder.exists() else []:
        m = re.search(r"_(\d{8})-\d{6}\.xlsx$", p.name)
        if m:
            stamps.setdefault(m.group(1), []).append(p)
    return dict(sorted(stamps.items(), reverse=True))


def latest_run(runs: list[dict], mode: str) -> dict | None:
    return next((r for r in runs if r["mode"] == mode), None)


def step3_items(rows: list[dict], ai_reads, golden_of) -> list[draft_eval.Item]:
    """Items for Step 3 from AI scoring files read as `reads` (`compare_run.read_human(paths, "AI")`): one per eval
    row, the AI's score as written in the file. A file of an earlier (strict) run has no confidence label."""
    from asics_agent.scoring.template_import import normalise_code

    scores = {}
    for read in ai_reads:
        for r in read.rows:
            scores[
                (r.city.casefold(), r.parastatal.casefold(), normalise_code(r.code) or r.code)
            ] = r.score
    items = []
    for r in rows:
        key = (r["city"].casefold(), r["parastatal"].casefold(), r["question"])
        items.append(
            draft_eval.Item(
                city=r["city"],
                section=r["section"],
                step="Step 3",
                golden=golden_of(r),
                score=scores.get(key),
                level="",
                unit=r["parastatal"],
                code=r["question"],
                split=r["split"],
            )
        )
    return items


def compute(
    settings,
    *,
    strict_runs: dict[str, dict],
    draft_runs: dict[str, dict],
    strict_ai: list[Path] | None,
    write_to: Path | None = None,
) -> dict:
    """{"strict": {"Step 2": table, "Step 3": table}, "draft": {...}, "excel": Path | None, "rows": n}.

    Each table is `draft_eval.table(items)` (a list of dicts). `strict_runs` and `draft_runs` map a city name to a
    run from `answers_runs`; `strict_ai` is the saved set of AI scoring files for the strict Step 3 side (None: no
    Step 3 numbers for it). The draft side's Step 3 is the live AI scoring files. With `write_to`, the script's own
    Excel report (the same one `eval_report.py` writes) is written there too."""
    import yaml

    er = load_script()
    rows = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text(encoding="utf-8"))[
        "rows"
    ]
    data = er.load_everything()
    golden = lambda r: er.golden_for(data, r)[0]  # noqa: E731

    def step2_items(runs):
        saved = {city: c["step2"] for city, c in data["cities"].items()}
        for city, c in data["cities"].items():
            run = runs.get(city)
            if run is not None:
                c["step2"] = er.step2_table(
                    data["settings"],
                    city.lower(),
                    c["unit_ids"],
                    data["raw_to_code"],
                    answers=run["workbook"],
                )
        try:
            return er.draft_items(rows, data, "Step 2")
        finally:
            for city, c in data["cities"].items():
                c["step2"] = saved[city]

    out: dict = {STRICT: {}, DRAFT: {}, "rows": len(rows), "excel": None}
    out[STRICT]["Step 2"] = draft_eval.table(step2_items(strict_runs))
    out[DRAFT]["Step 2"] = draft_eval.table(step2_items(draft_runs))
    out[DRAFT]["Step 3"] = draft_eval.table(er.draft_items(rows, data, "Step 3"))
    if strict_ai:
        from asics_agent.scoring import compare_run as cr

        reads = cr.read_human(list(strict_ai), "AI")
        out[STRICT]["Step 3"] = draft_eval.table(step3_items(rows, reads, golden))
    if write_to is not None:
        data["rows"] = rows
        from asics_agent import bank_version as bv

        data["bank_name"] = bv.bank_version(data["settings"].question_bank, data["bank"]).version
        er.write_results(Path(write_to), rows, data, er.usage_runs(data["settings"]), "")
        out["excel"] = Path(write_to)
    return out
