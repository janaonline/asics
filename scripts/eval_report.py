"""Eval report: how well the AI did against the people's scores, from the workbooks that already exist.

No model call and no web access. Reads: data/eval_set.yaml (the questions people scored, with a dev/test
split), the merged human scoring files, the Sources workbooks (Citation Sheet), the latest Step 2 answers
workbooks, the AI scoring copies (Step 3) and the usage records. Writes a results table per city, per
parastatal and overall, for the dev split, the test split and both:

  * source acquisition: of the links the people cited, how many have a Verified Citation Sheet row
    (found by the app / human-verified / not captured, kept apart)
  * Step 2: coverage (a score was proposed, of the rows people scored), agreement when both scored, false
    zeros (AI 0, person above 0), split by Status and by source origin
  * Step 3: the same, from the AI scoring workbooks
  * cost and time of the runs, from the usage records

    uv run python scripts/eval_report.py                    # print, and write scoring/2027/evals/eval_results_<date>.xlsx
    uv run python scripts/eval_report.py --record "label"   # also add one row to scoring/2027/evals/ASICS_2027_AI_Evals.xlsx

CAVEAT (printed with every report): the links people cited were added to the Citation Sheets of Bengaluru and
Bhubaneswar (the Human-Verified? rows), so these two cities are EASIER than a new city. Source acquisition
and agreement here are not what a new city would score.
"""

import argparse
import collections
import json
import subprocess
from datetime import datetime
from pathlib import Path

import yaml
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from asics_agent import bank_version as bv
from asics_agent import draft_eval, review_queue
from asics_agent import draft_mode as dm
from asics_agent import source_requirements as sr
from asics_agent.agent_setup import fingerprint
from asics_agent.categories import category_settings, load_bank
from asics_agent.config import PROJECT_ROOT, Settings, get_settings
from asics_agent.scoring import compare_run as cr
from asics_agent.scoring.compare import normalise_url
from asics_agent.scoring.human_merge import apply_provenance
from asics_agent.scoring.phase2 import phase2_status
from asics_agent.scoring.tolerance import close
from asics_agent.sources_workbook import read_sources_workbook, sources_path, workspace_for
from asics_agent.workbook import canonical_header, is_scoring_sheet

EVALS = PROJECT_ROOT / "scoring" / "2027" / "evals"
HISTORY = EVALS / "ASICS_2027_AI_Evals.xlsx"
CITIES = ("Bengaluru", "Bhubaneswar")
CAVEAT = (
    "CAVEAT: the links people cited were added to these two cities' Citation Sheets (Human-Verified? rows), "
    "so Bengaluru and Bhubaneswar are EASIER than a new city. Source acquisition and agreement here are "
    "not what a new city would score."
)
HISTORY_COLUMNS = [
    "Date",
    "Label",
    "Git commit",
    "agent_setup fingerprint",
    "Bank version",
    "Model",
    "Settings changed",
    "Split",
    "Human-scored rows",
    "Step 2 coverage",
    "Step 2 agreement",
    "Step 2 false zeros",
    "Step 3 coverage",
    "Step 3 agreement",
    "Step 3 false zeros",
    "Sources captured (of human links)",
    "Cost of the runs (US$)",
    "Minutes of the runs",
    "Question bank",
]


# -- reading ------------------------------------------------------------------------------------------
def _squash(raw: str) -> str:
    return "".join(ch for ch in raw if ch not in " -").upper()


def step2_table(
    settings, slug: str, unit_ids: dict, raw_to_code: dict, answers: Path | None = None
) -> dict:
    """{(unit, code): {"status", "score", "source_needed"}} from the city's latest Step 2 answers workbook
    (or from `answers`, a given run's workbook: the portal's Eval page compares a strict and a draft run)."""
    if answers is None:
        status = phase2_status(settings, slug)
        if status.answers is None:
            return {}
        answers = status.answers
    wb = load_workbook(answers, read_only=True, data_only=True)
    sheet = next((w for w in wb.worksheets if is_scoring_sheet(w.title)), None)
    if sheet is None:
        return {}
    rows = sheet.iter_rows(values_only=True)
    header = [canonical_header(str(h or "")) for h in next(rows, ())]
    col = {h: i for i, h in enumerate(header)}
    out = {}
    for r in rows:
        unit = unit_ids.get(str(r[col["Parastatal"]] or "").casefold())
        # a question's spelling differs between question banks ("SC-4" now, "SC 4" earlier): match on the
        # code without spaces and dashes, as Step 3 does
        code = raw_to_code.get(_squash(str(r[col["Question ID"]] or "")))
        if unit and code:
            out[(unit, code)] = {
                "status": str(r[col["Status"]] or "") if "Status" in col else "",
                "score": r[col["Proposed Score"]] if "Proposed Score" in col else None,
                "confidence": str(r[col["Confidence"]] or "") if "Confidence" in col else "",
                # a draft-mode row has a "What I Checked" record; an earlier (strict) run has none
                "checked": str(r[col["What I Checked"]] or "") if "What I Checked" in col else "",
                # what the answer rests on, for the Eval page's citation view
                "notes": str(r[col["Notes"]] or "") if "Notes" in col else "",
                "cid": str(r[col["Citation ID"]] or "") if "Citation ID" in col else "",
            }
    return out


def archived_files(settings) -> tuple[list[Path], list[Path]]:
    """(AI scoring files, merged people's files) kept by the template-changed rule: the newest
    `archive/<date>_earlier_template/` folder of scoring/<year>/ai and of scoring/<year>/merged. Empty lists
    when nothing was archived yet."""
    out = []
    for folder in (settings.scoring_dir / "ai", settings.scoring_dir / "merged"):
        newest = sorted((folder / "archive").glob("*_earlier_template")) if folder.exists() else []
        out.append(
            sorted(p for p in newest[-1].glob("*.xlsx") if not p.name.startswith(("~", ".")))
            if newest
            else []
        )
    return out[0], out[1]


def load_everything(archived: bool = False) -> dict:
    settings = category_settings(get_settings(), "parastatal")
    bank, _ = load_bank(settings)
    ai_paths, human_paths = (
        archived_files(settings) if archived else (cr.ai_files(settings), cr.human_files(settings))
    )
    if archived and not (ai_paths or human_paths):
        raise SystemExit(
            "No archived AI or merged files yet: they are archived the first time Step 3 or a merge runs "
            "with the new templates (scoring/<year>/ai/archive/<date>_earlier_template/)."
        )
    humans = cr.read_human(human_paths)
    apply_provenance(humans, settings)
    ais = cr.read_human(ai_paths, "AI")
    raw_to_code = {_squash(q.raw_id): q.id for q in bank.values()}
    data = {"settings": settings, "bank": bank, "cities": {}, "raw_to_code": raw_to_code}
    for name in CITIES:
        slug = name.lower()
        city = cr.find_city(settings, name)
        comp = cr.compare_city_files(settings, city, humans, human_paths=human_paths, ai_reads=ais)
        ws = workspace_for(settings.outputs_dir, slug)
        parastatals, citations, _ = read_sources_workbook(sources_path(ws, slug), ws / "evidence")
        unit_ids = {}
        for p in parastatals:
            unit_ids[p.id.casefold()] = p.id
            unit_ids[p.name.casefold()] = p.id
        data["cities"][name] = {
            "rows": {(r.unit, r.code): r for r in comp.rows},
            "citations": citations,
            "step2": step2_table(settings, slug, unit_ids, raw_to_code),
            "parastatals": {p.id: p for p in parastatals},
            "unit_ids": unit_ids,
        }
    from asics_agent import eval_view, run_info
    from asics_agent.scoring.template_fill import read_info

    step2 = run_info.combine_modes(
        [
            m
            for name in CITIES
            if (runs := eval_view.answers_runs(settings.outputs_dir, name))
            and (m := runs[0]["file_mode"])
        ]
    )
    step3 = run_info.combine_modes([run_info.step3_mode(read_info(p)) for p in ai_paths])
    data["modes_text"] = run_info.modes_text(step2, step3, settings.answer_mode)
    data["mode_warnings"] = run_info.mode_warnings(step2, step3, settings.answer_mode)
    data["golden"] = review_queue.golden(
        review_queue.reviews_path(settings.outputs_root or settings.outputs_dir)
    )
    return data


# -- metrics ------------------------------------------------------------------------------------------
def score_metrics(pairs: list[tuple[float, float | None]]) -> dict:
    """pairs of (human score, AI score or None)."""
    n = len(pairs)
    scored = [(h, a) for h, a in pairs if a is not None]
    agree = [1 for h, a in scored if close(a, h)]
    false0 = [1 for h, a in scored if float(a) == 0 and float(h) > 0]
    return {
        "human_scored": n,
        "coverage": f"{len(scored)} of {n} ({100 * len(scored) / n:.0f}%)" if n else "-",
        "agreement": f"{len(agree)} of {len(scored)} ({100 * len(agree) / len(scored):.0f}%)"
        if scored
        else "-",
        "false_zeros": len(false0),
    }


def points_off(human, ai) -> float | None:
    """AI minus person (+ means the AI scored higher); None when the AI left the row blank."""
    return None if ai is None else round(float(ai) - float(human), 4)


def match_text(human, ai) -> str:
    """Yes / No (within the 0.02 tolerance); "" when the AI left the row blank."""
    return "" if ai is None else ("Yes" if close(ai, human) else "No")


def error_stats(pairs: list[tuple[float, float | None]]) -> dict:
    """Over the rows the AI scored: how many, the mean absolute error and the mean signed error
    (AI minus person; + means the AI is higher on average)."""
    diffs = [float(a) - float(h) for h, a in pairs if a is not None]
    if not diffs:
        return {"count": 0, "mean_abs": None, "mean_signed": None}
    return {
        "count": len(diffs),
        "mean_abs": round(sum(abs(d) for d in diffs) / len(diffs), 3),
        "mean_signed": round(sum(diffs) / len(diffs), 3),
    }


def row_results(rows: list[dict], data: dict) -> list[dict]:
    """One entry per eval row with the person's score, each step's score, Match and Points off."""
    out = []
    for r in rows:
        c = data["cities"][r["city"]]
        cmp_row = c["rows"].get((r["parastatal"], r["question"]))
        s2 = c["step2"].get((r["parastatal"], r["question"]), {}).get("score")
        s3 = cmp_row.ai_score if cmp_row is not None and cmp_row.ai_score_from == "Step 3" else None
        h = r["human_score"]
        out.append(
            {
                "city": r["city"],
                "parastatal": r["parastatal"],
                "question": r["question"],
                "section": r["section"],
                "split": r["split"],
                "methodology_changed": "Yes" if r.get("methodology_changed") else "",
                "human": h,
                "step2": s2,
                "step2_match": match_text(h, s2),
                "step2_off": points_off(h, s2),
                "step3": s3,
                "step3_match": match_text(h, s3),
                "step3_off": points_off(h, s3),
            }
        )
    return out


def error_groups(results: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """(level, group, rows): overall, then per city, then per section."""
    groups = [("Overall", "all", results)]
    for key, level in (("city", "City"), ("section", "Section")):
        for g in sorted({r[key] for r in results}):
            groups.append((level, g, [r for r in results if r[key] == g]))
    return groups


def acquisition(rows: list[dict], data: dict) -> dict:
    """Of the links people cited in these rows (distinct per city, agency and normalised address)."""
    seen, tally = set(), collections.Counter()
    for r in rows:
        cits = data["cities"][r["city"]]["citations"]
        for url in r["human_sources"]:
            key = (r["city"], r["parastatal"], normalise_url(url))
            if key in seen:
                continue
            seen.add(key)
            mine = [
                c
                for c in cits
                if c.parastatal_id in (r["parastatal"], "All parastatals")
                and normalise_url(c.url) == key[2]
            ]
            ver = [c for c in mine if c.verification_status == "Verified"]
            if any(c.human_verified for c in ver):
                tally["human-verified"] += 1
            elif ver:
                tally["found by the app"] += 1
            else:
                tally["not captured"] += 1
    total = sum(tally.values())
    return {
        "links_cited": total,
        "found by the app": tally["found by the app"],
        "human-verified": tally["human-verified"],
        "not captured": tally["not captured"],
        "captured": f"{total - tally['not captured']} of {total}" if total else "-",
    }


def table_for(rows: list[dict], data: dict) -> dict:
    s2, s3 = [], []
    by_status: dict[str, list] = collections.defaultdict(list)
    by_origin: dict[str, list] = collections.defaultdict(list)
    for r in rows:
        c = data["cities"][r["city"]]
        cmp_row = c["rows"].get((r["parastatal"], r["question"]))
        a2 = c["step2"].get((r["parastatal"], r["question"]), {})
        h = r["human_score"]
        s2.append((h, a2.get("score")))
        by_status[a2.get("status") or "no answer"].append((h, a2.get("score")))
        s3.append(
            (
                h,
                cmp_row.ai_score
                if cmp_row is not None and cmp_row.ai_score_from == "Step 3"
                else None,
            )
        )
        by_origin[(cmp_row.source_origin if cmp_row is not None else "") or "App-found"].append(
            (h, a2.get("score"))
        )
    return {
        "step2": score_metrics(s2),
        "step3": score_metrics(s3),
        "acquisition": acquisition(rows, data),
        "by_status": {k: score_metrics(v) for k, v in sorted(by_status.items())},
        "by_origin": {k: score_metrics(v) for k, v in sorted(by_origin.items())},
    }


# -- draft mode ---------------------------------------------------------------------------------------------
def _norm(text) -> str:
    return review_queue._norm(text)


def golden_for(data: dict, row: dict) -> tuple[float, bool]:
    """(the golden score, reviewed?) of an eval row: a reviewer's final score from the reviews file when
    there is one for this city, agency and question, else the person's score in the eval set."""
    rec = data.get("golden", {}).get((_norm(row["city"]), _norm(row["parastatal"]), _norm(row["question"])))
    if rec is None:  # the reviews file may hold the agency's full name
        unit_names = {v: k for k, v in data["cities"][row["city"]]["unit_ids"].items() if k != v.casefold()}
        name = unit_names.get(row["parastatal"], "")
        rec = data.get("golden", {}).get((_norm(row["city"]), _norm(name), _norm(row["question"])))
    return (float(rec["final_score"]), True) if rec else (float(row["human_score"]), False)


def draft_items(rows: list[dict], data: dict, step: str) -> list[draft_eval.Item]:
    """Items for Step 2 or Step 3 of a draft-mode run (a strict-mode row has no confidence level)."""
    items = []
    for r in rows:
        c = data["cities"][r["city"]]
        key = (r["parastatal"], r["question"])
        golden, _ = golden_for(data, r)
        if step == "Step 2":
            a = c["step2"].get(key, {})
            score, level = a.get("score"), (draft_eval.level_of(a.get("confidence")) if a.get("checked") else "")
        else:
            cmp_row = c["rows"].get(key)
            from3 = cmp_row is not None and cmp_row.ai_score_from == "Step 3"
            score = cmp_row.ai_score if from3 else None
            level = cmp_row.ai_level if from3 else ""
        items.append(
            draft_eval.Item(
                city=r["city"], section=r["section"], step=step, golden=golden,
                score=score, level=level, unit=r["parastatal"], code=r["question"], split=r["split"],
            )
        )
    return items


def simulate_items(rows: list[dict], data: dict) -> list[draft_eval.Item]:
    """The free simulation: draft mode's rules applied to the facts of the existing run (no model call)."""
    from asics_agent import cutoff
    from asics_agent.links import marks
    from asics_agent.models import ALL_PARASTATALS

    rule = cutoff.rule_from(data["settings"])
    root = data["settings"].outputs_root or data["settings"].outputs_dir
    items = []
    for r in rows:
        c = data["cities"][r["city"]]
        key = (r["parastatal"], r["question"])
        cmp_row = c["rows"].get(key)
        s2 = c["step2"].get(key, {})
        par = c["parastatals"].get(r["parastatal"])
        cits = [x for x in c["citations"] if x.parastatal_id in (r["parastatal"], ALL_PARASTATALS)]
        req = sr.required_for(r["question"])
        facts = {
            "ai": cmp_row.ai_score if cmp_row else None,
            "status": s2.get("status", ""),
            "benchmark": r["question"] in ("SC 2", "SC 12a", "SC 12b"),
            "zero_kind": req.zero_kind if req else "",
        }
        if req is not None and par is not None:
            decision = sr.decide_zero(req, par, cits, rule=rule)
            search = dm.local_search(root, city=r["city"], agency=r["parastatal"], req=req, shared_agency=ALL_PARASTATALS)
            by_id = {x.citation_id: x for x in cits}
            facts.update(
                zero_state=decision.state,
                crawl=sr.crawl_status(par, cits)[0],
                own_hits=search.own_hits,
                archived=any(
                    marks.cannot_support_zero(by_id[x.citation_id].copy_type)
                    for x in decision.gate.rows
                    if x.citation_id in by_id
                ),
            )
        score, level, _why = draft_eval.simulate(facts)
        items.append(
            draft_eval.Item(
                city=r["city"], section=r["section"], step="Simulation", golden=float(golden_for(data, r)[0]),
                score=score, level=level, unit=r["parastatal"], code=r["question"], split=r["split"],
            )
        )
    return items


DRAFT_HEAD = [
    "Level", "Group", "Rows", "Draft score", "Coverage", "Agree", "Agreement", "False zeros",
    "To check", "Share to check", "After review (agreement)", "Handled rows", "Average error",
    "Signed error (AI - person)",
]


def draft_sheet(wb, title: str, items: list[draft_eval.Item], note: str = "") -> None:
    ws = wb.create_sheet(title[:31])
    ws.append(DRAFT_HEAD)
    for c in ws[1]:
        c.font = Font(bold=True)
    for m in draft_eval.table(items):
        ws.append(
            [m["level"], m["group"], m["rows"], m["drafted"], m["coverage"], m["agree"], m["agreement"],
             m["false_zeros"], m["review"], m["review_share"], m["after_review"], m["after_review_n"], m["mean_abs"], m["mean_signed"]]
        )
    if note:
        ws.append([])
        ws.append([note])
    for col in "ABCDEFGHIJKLMN":
        ws.column_dimensions[col].width = 20


def reviewed_items(data: dict) -> list[draft_eval.Item]:
    """The rows a reviewer decided (the reviews file), against the draft they reviewed."""
    out = []
    for (city_n, unit_n, q_n), rec in data.get("golden", {}).items():
        for name, c in data["cities"].items():
            if _norm(name) != city_n:
                continue
            unit = next((v for k, v in c["unit_ids"].items() if _norm(k) == unit_n or _norm(v) == unit_n), None)
            code = next((k[1] for k in c["step2"] if _norm(k[1]) == q_n and k[0] == unit), None)
            a = c["step2"].get((unit, code), {}) if unit and code else {}
            out.append(
                draft_eval.Item(
                    city=name, section=(code or "").split()[0] if code else "", step="Step 2",
                    golden=float(rec["final_score"]), score=a.get("score"),
                    level=draft_eval.level_of(a.get("confidence")) if a.get("checked") else "",
                    unit=unit or "", code=code or "", split="reviewed",
                )
            )
    return out


def usage_runs(settings) -> list[dict]:
    out = []
    folder = settings.outputs_root / "_app" / "usage" if settings.outputs_root else None
    for f in sorted((folder or Path()).glob("*.json")) if folder and folder.exists() else []:
        d = json.loads(f.read_text())
        if d.get("category") not in (None, "parastatal"):
            continue
        minutes = None
        try:
            minutes = round(
                (
                    datetime.fromisoformat(d["finished"]) - datetime.fromisoformat(d["started"])
                ).total_seconds()
                / 60,
                1,
            )
        except (KeyError, TypeError, ValueError):
            pass
        out.append(
            {
                "file": f.name,
                "step": d.get("step"),
                "cities": ", ".join(d.get("cities") or []),
                "usd": d.get("total_usd"),
                "minutes": minutes,
            }
        )
    return out


# -- output -------------------------------------------------------------------------------------------
def unchanged(rows: list[dict]) -> list[dict]:
    """The rows whose question did not change in the 24 Nov 2026 bank (methodology_changed is false)."""
    return [r for r in rows if not r.get("methodology_changed")]


def without_human_score(data: dict) -> list[str]:
    """Scored questions of the current bank that no row of the eval set covers: "no human score yet"."""
    covered = {r["question"] for r in data["rows"]} if "rows" in data else set()
    return sorted(q.id for q in data["bank"].values() if not q.is_rollup and q.id not in covered)


def split_rows(rows: list[dict]) -> dict[str, list[dict]]:
    return {
        "dev": [r for r in rows if r["split"] == "dev"],
        "test": [r for r in rows if r["split"] == "test"],
        "both": rows,
    }


def step1_sheet(wb, rows: list[dict], data: dict) -> None:
    """The "Step 1 by city" sheet: DEV (Bengaluru) and TEST (Bhubaneswar test rows), shown separately."""
    from asics_agent import eval_view

    ws = wb.create_sheet("Step 1 by city")
    ws.append(
        [
            "Step 1 (finding links) by city. DEV and TEST are separate. The overall numbers on the other sheets are unchanged."
        ]
    )
    for g in eval_view.step1_report(rows, data):
        c = g["capture"]
        ws.append([])
        ws.append([g["group"], f"{g['rows']} human-scored rows"])
        ws[ws.max_row][0].font = Font(bold=True)
        ws.append(["Link capture", f"{c['links']} distinct team links"])
        ws.append(["  Found (same address)", c["exact"]])
        ws.append(
            [
                "  Found by soft match (same site and page type, or same document at another address)",
                c["soft"],
            ]
        )
        ws.append(["  Not found", c["not_found"]])
        ws.append(["Stage drop-off (link uses)"])
        for stage, n in g["stages"].items():
            ws.append([f"  {stage}", n])
        ws.append(
            [
                f"Home page correct: {g['home_right']} (EVALUATION ONLY: the expected domains are in "
                "data/eval_expected_sites.yaml, which Step 1 never reads)"
            ]
        )
        ws.append(
            ["  City", "Agency", "Expected domain (evaluation only)", "Domain in the sheet", "Home page"]
        )
        for h in g["homes"]:
            ws.append(
                [
                    "  " + h["City"],
                    h["Agency"],
                    h["Expected domain"],
                    h["In the sheet"],
                    h["Home page"],
                ]
            )
    ws.column_dimensions["A"].width = 70


def write_results(
    path: Path, rows: list[dict], data: dict, runs: list[dict], bank_label: str = ""
) -> dict:
    wb = Workbook()
    wb.remove(wb.active)
    summary = {}
    levels = [
        ("Overall", lambda r: "all", rows),
        ("Overall (unchanged questions)", lambda r: "all", unchanged(rows)),
        ("By city", lambda r: r["city"], rows),
        ("By parastatal", lambda r: f"{r['city']} / {r['parastatal']}", rows),
    ]
    for level, keyfn, level_rows in levels:
        if not level_rows:
            continue
        ws = wb.create_sheet(level[:31])
        head = [
            "Group",
            "Split",
            "Human-scored rows",
            "Step 2 coverage",
            "Step 2 agreement",
            "Step 2 false zeros",
            "Step 3 coverage",
            "Step 3 agreement",
            "Step 3 false zeros",
            "Links cited",
            "Captured",
            "Found by the app",
            "Human-verified",
            "Not captured",
        ]
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
        groups = sorted({keyfn(r) for r in level_rows})
        for g in groups:
            for split, sub in split_rows([r for r in level_rows if keyfn(r) == g]).items():
                if not sub:
                    continue
                t = table_for(sub, data)
                ws.append(
                    [
                        g,
                        split,
                        t["step2"]["human_scored"],
                        t["step2"]["coverage"],
                        t["step2"]["agreement"],
                        t["step2"]["false_zeros"],
                        t["step3"]["coverage"],
                        t["step3"]["agreement"],
                        t["step3"]["false_zeros"],
                        t["acquisition"]["links_cited"],
                        t["acquisition"]["captured"],
                        t["acquisition"]["found by the app"],
                        t["acquisition"]["human-verified"],
                        t["acquisition"]["not captured"],
                    ]
                )
                if level == "Overall":
                    summary[split] = t
                elif level.startswith("Overall (unchanged"):
                    summary[f"{split} (unchanged questions)"] = t
        for col in "ABCDEFGHIJKLMN":
            ws.column_dimensions[col].width = 22
    ws = wb.create_sheet("Step 2 by status and origin")
    ws.append(
        ["Split", "Kind", "Value", "Human-scored rows", "Coverage", "Agreement", "False zeros"]
    )
    for split, sub in split_rows(rows).items():
        t = table_for(sub, data)
        for kind, block in (("Status", t["by_status"]), ("Source origin", t["by_origin"])):
            for k, m in block.items():
                ws.append(
                    [
                        split,
                        kind,
                        k,
                        m["human_scored"],
                        m["coverage"],
                        m["agreement"],
                        m["false_zeros"],
                    ]
                )
    results = row_results(rows, data)
    ws = wb.create_sheet("Rows")
    ws.append(
        [
            "City",
            "Agency",
            "Question",
            "Section",
            "Split",
            "Question changed",
            "Person's score",
            "Step 2 score",
            "Step 2 Match",
            "Step 2 Points off",
            "Step 3 score",
            "Step 3 Match",
            "Step 3 Points off",
        ]
    )
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in results:
        ws.append(
            [
                r["city"],
                r["parastatal"],
                r["question"],
                r["section"],
                r["split"],
                r["methodology_changed"],
                r["human"],
                r["step2"],
                r["step2_match"],
                r["step2_off"],
                r["step3"],
                r["step3_match"],
                r["step3_off"],
            ]
        )
    ws.freeze_panes = "D2"
    ws = wb.create_sheet("Average error")
    ws.append(
        [
            "Level",
            "Group",
            "Step",
            "Rows the AI scored",
            "Average error (absolute)",
            "Average error (signed, AI - person)",
        ]
    )
    for c in ws[1]:
        c.font = Font(bold=True)
    for level, g, sub in error_groups(results):
        for step, key in (("Step 2", "step2"), ("Step 3", "step3")):
            e = error_stats([(r["human"], r[key]) for r in sub])
            ws.append([level, g, step, e["count"], e["mean_abs"], e["mean_signed"]])
    ws.append([])
    ws.append(
        [
            "Match is Yes when the AI and the person differ by at most 0.02. Points off and the signed error are AI minus person: "
            "+ means the AI scored higher. Only rows the AI scored are counted."
        ]
    )
    draft_total = 0
    for step in ("Step 2", "Step 3"):
        items = draft_items(rows, data, step)
        if any(i.level in dm.LEVELS for i in items):  # a draft-mode run
            draft_sheet(wb, f"Draft mode {step}", items)
            draft_total += 1
            summary[f"draft {step}"] = draft_eval.table(items)
    reviewed = reviewed_items(data)
    if reviewed:
        draft_sheet(wb, "Reviewed rows", reviewed, "Golden score = the reviewer's final score (reviews file).")
        summary["reviewed"] = draft_eval.table(reviewed)
    step1_sheet(wb, rows, data)
    ws = wb.create_sheet("Runs (cost and time)")
    ws.append(["Usage file", "Step", "Cities", "US$", "Minutes"])
    for r in runs:
        ws.append([r["file"], r["step"], r["cities"], r["usd"], r["minutes"]])
    ws = wb.create_sheet("Read me")
    ws.append(
        [f"Question bank: {bank_label or 'not labelled'} (current bank {data['bank_name']})."]
    )
    ws.append([f"Mode: {data.get('modes_text', 'unknown')}"])
    for note in data.get("mode_warnings", []):
        ws.append([f"Warning: {note}"])
    ws.append(
        [
            "'Overall (unchanged questions)' leaves out the rows whose question changed in the 24 Nov 2026 question "
            "bank (methodology_changed in data/eval_set.yaml): a score made before then answered the earlier version. "
            "Compare runs made with different banks on that sheet only."
        ]
    )
    gaps = without_human_score(data)
    if gaps:
        ws.append([f"No human score yet: {', '.join(gaps)}."])
    ws.append([CAVEAT])
    ws.append(
        [
            "Rows are the questions people scored in data/eval_set.yaml (answerable questions only, no roll-ups); dev and test halves are balanced by section and by zero versus points."
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return summary


def settings_changed(settings) -> str:
    names = [
        "required_sources",
        "human_verified_sources",
        "crawl_max_pages",
        "crawl_incomplete_on_dead_link",
        "find_sources_max_uses",
        "max_evidence_chars",
        "batch_answers",
        "answer_mode",
    ]
    out = []
    for n in names:
        default = (
            Settings.__dataclass_fields__[n].default if n in Settings.__dataclass_fields__ else None
        )
        if getattr(settings, n, None) != default:
            out.append(f"{n}={getattr(settings, n, None)}")
    return "; ".join(out) or "none"


def record(label: str, summary: dict, data: dict, runs: list[dict], bank_label: str = "") -> None:
    """Append one row per split to the history workbook. Rows already there are never changed or removed
    (the baseline stays); a "Question bank" column is added at the end when the workbook lacks it."""
    settings = data["settings"]
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=PROJECT_ROOT
    ).stdout.strip()
    version = bv.bank_version(settings.question_bank, data["bank"])
    if HISTORY.exists():
        wb = load_workbook(HISTORY)
        ws = wb["Runs"]
    else:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "Runs"
        ws.append(HISTORY_COLUMNS)
        for c in ws[1]:
            c.font = Font(bold=True)
    if "Question bank" not in [c.value for c in ws[1]]:
        ws.cell(1, ws.max_column + 1, "Question bank").font = Font(bold=True)
    if "Mode" not in [c.value for c in ws[1]]:
        ws.cell(1, ws.max_column + 1, "Mode").font = Font(bold=True)
    bank_col = [c.value for c in ws[1]].index("Question bank") + 1
    mode_col = [c.value for c in ws[1]].index("Mode") + 1
    cost = round(sum(r["usd"] or 0 for r in runs), 2)
    minutes = round(sum(r["minutes"] or 0 for r in runs), 1)
    for split in ("dev", "test", "both"):
        t = summary.get(split)
        if not t:
            continue
        ws.append(
            [
                datetime.now().isoformat(timespec="minutes"),
                label,
                commit,
                fingerprint(settings.agent_setup_dir),
                version.version if version else "",
                settings.model,
                settings_changed(settings),
                split,
                t["step2"]["human_scored"],
                t["step2"]["coverage"],
                t["step2"]["agreement"],
                t["step2"]["false_zeros"],
                t["step3"]["coverage"],
                t["step3"]["agreement"],
                t["step3"]["false_zeros"],
                t["acquisition"]["captured"],
                cost,
                minutes,
            ]
        )
        ws.cell(ws.max_row, bank_col, bank_label)
        ws.cell(ws.max_row, mode_col, data.get("modes_text", "unknown"))
    wb.save(HISTORY)


def print_simulation(rows: list[dict], data: dict) -> int:
    """The free simulation of draft mode, with strict mode beside it (nothing is written)."""
    print("SIMULATION (no model call): draft mode's rules on the existing run's facts. A row with doubtful\n"
          "evidence and no AI score is Needs confirmation WITHOUT a draft score: a model call would be needed.\n")
    for label, sub in (("DEV", [r for r in rows if r["split"] == "dev"]), ("TEST", [r for r in rows if r["split"] == "test"]), ("ALL", rows)):
        if not sub:
            continue
        items = simulate_items(sub, data)
        m = draft_eval.metrics(items)
        step3 = [i for i in draft_items(sub, data, "Step 3")]
        strict = [i for i in step3 if i.drafted]
        print(f"[{label}] {m['rows']} rows | draft: coverage {m['coverage']}, agreement {m['agreement']}, "
              f"false zeros {m['false_zeros']}, to check {m['review_share']}, after review {m['after_review']}"
              f" | strict (Step 3): {len(strict)} answered, {sum(i.agrees for i in strict)} agree")
        if label == "ALL":
            for t in draft_eval.table(items):
                print(f"   {t['level']:<11} {t['group']:<28} rows {t['rows']:>3}  drafted {t['drafted']:>3}  agree {t['agreement']:<14} false0 {t['false_zeros']}  check {t['review_share']}")
    return 0


def print_step1(rows: list[dict]) -> int:
    """Print the Step 1 report by city. Reads only the Sources workbooks (nothing is written)."""
    from asics_agent import eval_view

    groups = eval_view.step1_only(category_settings(get_settings(), "parastatal"), rows)
    if not any(g["rows"] for g in groups):
        print("No Sources workbook of the eval cities found in the outputs folder in use.")
    for g in groups:
        c = g["capture"]
        print(f"\n{g['group']}: {g['rows']} rows")
        print(
            f"  Team links: {c['links']} | same address {c['exact']} | soft match {c['soft']} | not found {c['not_found']}"
        )
        print("  Stage drop-off (link uses): " + ", ".join(f"{k} {v}" for k, v in g["stages"].items()))
        print(f"  Home page correct: {g['home_right']} (evaluation only)")
        for h in g["homes"]:
            print(
                f"    {h['City']} {h['Agency']}: expected {h['Expected domain'] or '-'}, "
                f"sheet {h['In the sheet'] or '-'} -> {h['Home page']}"
            )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-set", type=Path, default=PROJECT_ROOT / "data" / "eval_set.yaml")
    ap.add_argument(
        "--out", type=Path, default=EVALS / f"eval_results_{datetime.now():%Y%m%d}.xlsx"
    )
    ap.add_argument(
        "--record", metavar="LABEL", help="also add one row per split to the evals history workbook"
    )
    ap.add_argument(
        "--bank-label",
        default="",
        help='name the question bank of these numbers, e.g. "bank v1" (25 Nov) or "bank v2"',
    )
    ap.add_argument(
        "--archived",
        action="store_true",
        help="read the AI and merged files kept by the template-changed rule (the earlier bank's work) instead of the live ones",
    )
    ap.add_argument(
        "--unchanged-only",
        action="store_true",
        help="count only the rows whose question did not change",
    )
    ap.add_argument(
        "--step1-only",
        action="store_true",
        help="free: print the Step 1 report by city (DEV, TEST) from the Sources workbooks of the outputs folder in use",
    )
    ap.add_argument(
        "--simulate",
        action="store_true",
        help="free: apply draft mode's rules to the existing run (no model call) and print the table, by split",
    )
    args = ap.parse_args(argv)
    rows = yaml.safe_load(args.eval_set.read_text())["rows"]
    if args.step1_only:
        return print_step1(rows)
    data = load_everything(args.archived)
    data["rows"] = rows
    from asics_agent import bank_version as _bv

    data["bank_name"] = _bv.bank_version(data["settings"].question_bank, data["bank"]).version
    if args.unchanged_only:
        rows = unchanged(rows)
    if args.simulate:
        return print_simulation(rows, data)
    runs = usage_runs(data["settings"])
    summary = write_results(args.out, rows, data, runs, args.bank_label)
    if args.bank_label:
        print(f"Question bank of these numbers: {args.bank_label}")
    print(CAVEAT, "\n")
    for split in (
        "dev",
        "test",
        "both",
        "dev (unchanged questions)",
        "test (unchanged questions)",
        "both (unchanged questions)",
    ):
        if split not in summary:
            continue
        t = summary[split]
        print(
            f"[{split}] {t['step2']['human_scored']} rows | Step 2: coverage {t['step2']['coverage']}, agreement {t['step2']['agreement']}, false zeros {t['step2']['false_zeros']}"
            f" | Step 3: coverage {t['step3']['coverage']}, agreement {t['step3']['agreement']}, false zeros {t['step3']['false_zeros']}"
            f" | links captured {t['acquisition']['captured']} (app {t['acquisition']['found by the app']}, human-verified {t['acquisition']['human-verified']}, not captured {t['acquisition']['not captured']})"
        )
    gaps = without_human_score(data)
    if gaps:
        print(f"\nNo human score yet: {', '.join(gaps)}")
    print(f"\nwrote {args.out}")
    if args.record:
        record(args.record, summary, data, runs, args.bank_label)
        print(f"added a row per split to {HISTORY}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
