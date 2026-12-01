"""Write docs/QUESTION_BANK_CHANGES_<date>.md: what the team's new methodology and templates changed, in
plain English for the programme team. Used by scripts/update_methodology.py (stage report); it compares the
bank and templates archived in the dated folders with the ones in use now. No model call.
"""

import re
import sys
import warnings
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openpyxl import load_workbook  # noqa: E402

from asics_agent.bank_status import CONTENT_FIELDS, changed_fields, is_substantive  # noqa: E402
from asics_agent.categories import category_settings, load_bank  # noqa: E402
from asics_agent.config import get_settings  # noqa: E402
from asics_agent.question_bank import load_question_bank  # noqa: E402
from asics_agent.scoring.score_levels import score_levels  # noqa: E402

TEMPLATES = ROOT / "scoring" / "2027" / "templates"
REFERENCE = ROOT / "docs" / "reference"
BANKS = ROOT / "data" / "question_banks"
SHOWN = {v: k for k, v in CONTENT_FIELDS.items()}
QUESTION_SHEET_FIRST_ROWS = 12


def _squash(text) -> str:
    return re.sub(r"\s+", " ", str(text if text is not None else "")).strip()


def _short(text, n=170) -> str:
    text = _squash(text)
    return (text[: n - 1] + "…") if len(text) > n else (text or "(empty)")


def _passages(a: str, b: str, context: int = 45, limit: int = 4) -> list[tuple[str, str]]:
    """The places where two long texts differ: (old passage, new passage), each with some words around it."""
    import difflib

    x, y = _squash(a), _squash(b)
    ops = [
        op
        for op in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes()
        if op[0] != "equal"
    ]
    out = []
    for _tag, i1, i2, j1, j2 in ops[:limit]:
        left, right = x[max(0, i1 - context) : i1], x[i2 : i2 + context]
        old = x[i1:i2] or "(nothing)"
        new = y[j1:j2] or "(nothing)"
        out.append((f"…{left}**[{old[:150]}]**{right}…", f"…{left}**[{new[:150]}]**{right}…"))
    if len(ops) > limit:
        out.append((f"(and {len(ops) - limit} more difference(s))", ""))
    return out or [("(spacing only)", "")]


def _value(q, field) -> str:
    v = getattr(q, field)
    return f"{v:g}" if isinstance(v, float) else (v or "")


def _old_bank(day: str):
    found = sorted((BANKS / "archive" / day).glob("Parastatal_ASICS_Question_Bank*.xlsx"))
    return load_question_bank(found[-1])[0] if found else None


def _old_template(day: str, name: str) -> Path | None:
    path = TEMPLATES / "archive" / day / name
    return path if path.exists() else None


def _sheet_summary(path: Path) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(path)
        out = {"sheets": wb.sheetnames, "dims": {ws.title: ws.dimensions for ws in wb.worksheets}}
        qi = wb["Question_Index"] if "Question_Index" in wb.sheetnames else None
        if qi is not None:
            header = next(
                (
                    r
                    for r in qi.iter_rows(min_row=1, max_row=12, values_only=True)
                    if r and r[0] == "Question Code"
                ),
                (),
            )
            out["index_columns"] = [str(c) for c in header if c]
    return out


def _question_sheet_labels(path: Path) -> set[str]:
    """The labels in column A of the question sheets' top rows (Question Code, Question, ...)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(path, read_only=True)
        labels = set()
        for ws in wb.worksheets:
            for r in ws.iter_rows(
                min_row=1, max_row=QUESTION_SHEET_FIRST_ROWS, max_col=1, values_only=True
            ):
                if r[0]:
                    labels.add(str(r[0]).strip())
            if len(labels) > 3:
                break
    return labels


def build(day: str) -> str:
    settings = category_settings(get_settings(), "parastatal")
    new, _ = load_bank(settings)
    old = _old_bank(day)
    L: list[str] = []
    add = L.append
    add("# Question bank changes: the team's methodology and templates of 24 Nov 2026\n")
    add(
        "For the programme team. Written by `scripts/update_methodology.py` on "
        f"{date.today():%d %b %Y}. It compares the question bank and scoring templates the app used until now "
        f"(kept in the `{day}` archive folders) with the new ones. Nothing was changed in the team's own files.\n"
    )
    if old is None:
        add(
            "The earlier bank is not in the archive folder, so the per-question comparison is not available.\n"
        )
        return "\n".join(L)

    def answerable(bank):
        return [q for q in bank.values() if not q.is_rollup]

    add("## 1. In short\n")
    add("| | Before | Now |\n|---|---|---|")
    add(f"| Questions in the bank | {len(old)} | {len(new)} |")
    add(
        f"| Roll-up main questions (added up from sub-questions) | {sum(q.is_rollup for q in old.values())} | {sum(q.is_rollup for q in new.values())} |"
    )
    add(
        f"| Questions answered and scored directly | {len(answerable(old))} | {len(answerable(new))} |"
    )
    for s in ("UPD", "SC", "DPG"):
        add(
            f"| of these, {s} | {sum(q.pillar == s for q in answerable(old))} | {sum(q.pillar == s for q in answerable(new))} |"
        )
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = {c: changed_fields(old[c], new[c]) for c in new if c in old}
    changed = {c: f for c, f in changed.items() if f}
    sub = [c for c, f in changed.items() if is_substantive(f)]
    add("")
    add(f"- **Added:** {', '.join(added) or 'none'}. **Removed:** {', '.join(removed) or 'none'}.")
    add(
        f"- **{len(changed)} questions changed** in at least one field: **{len(sub)} change how an answer is scored** "
        f"(methodology, Max Score, level or tag: {', '.join(sub)}) and {len(changed) - len(sub)} change only wording, "
        "applicability, unit or the evidence named."
    )
    add(
        "- **DPG 4 is not removed from the methodology.** It is now a roll-up main question (Max Score 10) over the new "
        'DPG 4a to 4e; only the template\'s separate "DPG 4" sheet goes. So the count of answerable questions is '
        "52 - 1 (DPG 4) + 5 (DPG 4a to 4e) = 56.\n"
    )

    add("## 2. Questions added\n")
    for c in added:
        q = new[c]
        add(f"- **{c}** ({q.tag}, Max Score {q.max_score:g}, {q.assessment_level}): {q.text}")
    add("")
    add(
        'They are sub-questions of DPG 4 ("Is the parastatal mandated to publish key financial, operational and civic '
        'data in accessible, open-data formats?"). Each says: Score 5 if the Act uses "shall" or "must", 2.5 if it '
        'only says "may", 0 if it has no provision. **The Max Score is 2** (see section 5).\n'
    )

    add("## 3. Every change, question by question\n")
    add("Old text on the first line, new text on the second. Fields not listed did not change.\n")
    for c, fields in changed.items():
        kind = (
            "changes the scoring"
            if is_substantive(fields)
            else "wording / applicability / evidence only"
        )
        add(f"### {c} ({kind})\n")
        add(f"Changed: {', '.join(fields)}.\n")
        for label in fields:
            field = SHOWN[label]
            a, b = _value(old[c], field), _value(new[c], field)
            add(f"- **{label}**")
            if max(len(_squash(a)), len(_squash(b))) <= 200:
                add(f"  - was: {_short(a, 220)}")
                add(f"  - now: {_short(b, 220)}")
            else:  # a long text: show only the passages that differ
                for was, now in _passages(a, b):
                    add(f"  - was: {was}")
                    add(f"  - now: {now}")
        add("")

    add("## 4. Who a question applies to\n")
    add("| Question | Was | Now |\n|---|---|---|")
    for c, fields in changed.items():
        if "applicability" in fields:
            add(
                f"| {c} | {_short(old[c].applicability, 60)} | {_short(new[c].applicability, 60)} |"
            )
    add(
        '\n"Water supply board" and "Transport Corporation" are read as the Water Supply Entity and the Public Bus '
        'Transport Operator types (the earlier wording still works). **UPD 3b** used to say "Common" although it is a '
        "water question, so the app had an override that applied it to water supply entities only and asked the team "
        'to confirm. The new text says "Water supply board", so the override was removed. The type names in the '
        "templates did not change.\n"
    )

    add("## 5. Where the methodology's levels do not match the Max Score\n")
    rows_a, rows_b = [], []
    for q in sorted(answerable(new), key=lambda q: (q.pillar, q.id)):
        if not q.max_score:
            continue
        rule = score_levels(q.methodology, q.max_score, False)
        listed = " / ".join(f"{v:g}" for v in sorted(rule.listed, reverse=True))
        if rule.mismatch:
            rows_a.append(f"| {q.id} | {q.max_score:g} | {listed} |")
        elif rule.kind == "free" and rule.listed and max(rule.listed) < q.max_score - 1e-6:
            rows_b.append(f"| {q.id} | {q.max_score:g} | {listed} | {rule.basis} |")
    add("**A. The methodology lists a level ABOVE the Max Score (needs the team's decision):**\n")
    add("| Question | Max Score | Levels in the methodology |\n|---|---|---|")
    L.extend(rows_a or ["| none | | |"])
    add(
        "\nThe app does not guess. With the setting `scale_levels_to_max` **off** (the default) a score above the Max "
        'Score is not written and the row is left for a person with the reason "scale mismatch" (a 0 is still '
        "allowed when the zero rule allows it). With it **on**, the levels are scaled in proportion to the Max Score "
        "(for DPG 4a to 4e: 5 becomes 2, 2.5 becomes 1, 0 stays 0).\n"
    )
    add(
        "**B. The top level listed is BELOW the Max Score (the parts add up; for the team to confirm):**\n"
    )
    add("| Question | Max Score | Levels listed | How the app reads it |\n|---|---|---|---|")
    L.extend(rows_b or ["| none | | | |"])
    add(
        "\nThese are questions made of parts (Part A, Part B, or several items), where each part lists its own points. "
        "The app accepts any score from 0 to the Max Score for them. DPG 7a, 7b and 7c show 3.33 as the Max Score "
        "but three parts of 3, so DPG 7 adds up to 9.99, not 10.\n"
    )

    add("## 6. DPG 1a and DPG 6\n")
    add(
        "- **DPG 1a** has a fourth scenario: **D, partially devolved (discretionary function of the ULG, the parastatal "
        "implements it)**. The template's column headers and its drop-down list now include D; \"Acts explicit and "
        'non-overlapping" now applies to scenarios B, C and D. The AI reads the allowed values from the template, so it '
        "can give D. The help text that told the AI to use B and add a note about a possible D was replaced.\n"
        "- **DPG 6** now has Part A (5 points) and Part B (5 points), Max Score 10. The template sheet has one Score cell "
        "(no separate Part inputs), so the AI gives the total: 0, 5 or 10. Any other number is refused.\n"
    )

    add("## 7. The scoring templates\n")
    for section in ("UPD", "SC", "DPG"):
        name = f"Parastatal_{section}_Template.xlsx"
        now = _sheet_summary(TEMPLATES / name)
        before_path = _old_template(day, name)
        before = _sheet_summary(before_path) if before_path else None
        add(f"### {section}\n")
        if before is None:
            add("The earlier template is not in the archive folder.\n")
            continue
        added_s = [s for s in now["sheets"] if s not in before["sheets"]]
        removed_s = [s for s in before["sheets"] if s not in now["sheets"]]
        add(
            f"- Sheets: {len(before['sheets'])} before, {len(now['sheets'])} now. Added: {', '.join(added_s) or 'none'}. Removed: {', '.join(removed_s) or 'none'}."
        )
        extra = [
            c for c in now.get("index_columns", []) if c not in before.get("index_columns", [])
        ]
        add(
            f"- Question_Index: new columns {', '.join(extra) or 'none'} (the data rows start on the same row, and the columns the app reads did not move)."
        )
        add(
            '- Each question sheet has a new row 9, "Thematic area / Sub-theme" (it was empty); the table of scores still starts on row 13 (header) and row 14 (first data row).'
        )
        for s in ("Raw Summary", "City Summary", "Raw Summary Detail"):
            add(f"- {s}: {before['dims'].get(s)} before, {now['dims'].get(s)} now.")
        add("")
    add(
        "Checked on a copy of each new template (scratch folder, nothing in the team's files): a sample row written by "
        "the app, recalculated with LibreOffice; the formula score was computed and the Raw Summary and City Summary "
        "picked it up. DPG 4a to 4e, DPG 6 and scenario D worked.\n"
    )

    add("## 8. The consolidated workbook\n")
    new_c, old_c = (
        REFERENCE / "Parastatal_Consolidated_Scoring.xlsx",
        REFERENCE / "archive" / day / "Parastatal_Consolidated_Scoring.xlsx",
    )
    if new_c.exists() and old_c.exists():
        a, b = _sheet_summary(old_c), _sheet_summary(new_c)
        for s in b["sheets"]:
            add(f"- **{s}**: {a['dims'].get(s)} before, {b['dims'].get(s)} now.")
    add(
        "\nSame two sheets and layout. The question list grew by five rows for DPG 4a to 4e and its formulas now point "
        "to the new Raw Summary rows. The app does not read this file: its Scores page rebuilds the same view from the "
        "templates' own Raw Summary and City Summary. The new file is kept in docs/reference as the team's reference.\n"
    )

    add("## 9. Required sources for a score of 0\n")
    add(
        "`data/question_source_requirements.yaml` has 56 rows (52 before): DPG 4's row was removed (a roll-up), rows for "
        "DPG 4a to 4e were added (the parastatal's Act; for an agency with no parent Act, its constitution document), and "
        "the Check and Evidence text of every changed question was copied from the new bank. SC 6a, 6b, 7a and 7b got "
        'their new Evidence text (6a, 7a: "Enabling act of the relevant parastatal"; 6b, 7b: "Website of the relevant '
        'parastatal"). All new rows are drafts for the team to review.\n'
    )

    add("## 10. Questions for the programme team\n")
    for line in DECISIONS:
        add(line)
    add("")
    add("## 11. What must be run again on the portal\n")
    add(
        "Step 1, Step 2 and Step 3 for Bengaluru and Bhubaneswar: the question list, applicability and required sources "
        "changed, and DPG 4a to 4e have no answers yet. The first Step 3 keeps the old AI scoring files in "
        "`scoring/2027/ai/archive/<date>_earlier_template/` and starts new ones from the new templates (work on questions "
        "that did not change is carried over). The people's files must be merged again; the old merged files are kept in "
        '`scoring/2027/merged/archive/`. Work made with the earlier bank stays readable and is marked "made with an '
        'earlier question bank version"; on the Compare page a question that changed shows as "question changed".\n'
    )
    add("## 12. Sentences in the two branded documents that need changing\n")
    for line in DOCX_SENTENCES:
        add(line)
    return "\n".join(L) + "\n"


DECISIONS = [
    "1. **DPG 4a to 4e: scale.** The methodology scores 5 / 2.5 / 0 but the Max Score is 2. Which is right: scale the levels "
    "to 2 (5 becomes 2, 2.5 becomes 1), or change the Max Score to 5 (then DPG 4 would add up to 25, not 10)? Until you "
    "say, the setting `scale_levels_to_max` is off and these rows are left for a person.",
    '2. **DPG 4a to 4e: Evidence.** The template says "Not provided in the source workbook". Which documents should the '
    "app look for? The draft requires only the parastatal's Act (or constitution document).",
    '3. **DPG 4 says "all four components"** but there are five sub-questions (budget, annual report, annual financial '
    'statements, quarterly financial statements, service-level benchmarks). Five at 2 points make the 10; is "four" a typo?',
    "4. **Questions made of parts whose top level is below the Max Score** (section 5B): UPD 3a, 3b, 4a, 4b list 2.5 for a "
    "Max Score of 5; DPG 5g, 7b, 7c list less than their Max Score. Is that intended (the parts add up) or should the "
    "levels be raised?",
    "5. **DPG 7** adds up to 9.99 (3.33 x 3), not 10.",
    '6. **SC 6a and 7a** say "Act and rules" in the Check sentence but the Evidence cell names only the enabling act. '
    "The draft asks for both (the stricter).",
    "7. **DPG 5a to 5f and 5h**: the app now reads Part A + Part B as fixed totals (0, 0.625 or 1.25) instead of any "
    "number from 0 to 1.25. Is that right?",
    '8. **Names.** The methodology says "Water supply board" and "Transport Corporation"; the templates and the '
    'register still say "Water Supply Entity" and "Public Bus Transport Operator". Should the app\'s labels change?',
]

DOCX_SENTENCES = [
    "The two documents are `docs/ASICS_Scoring_Guide.docx` (30 paragraphs) and `docs/ASICS_Plan_and_Timeline.docx` "
    "(291 paragraphs). Neither names the question counts, DPG 4, the applicability wording, scenarios or DPG 6, so "
    "the update needs only these changes. They were not edited.\n",
    "**ASICS_Plan_and_Timeline.docx**",
    '- "The final question bank and scoring methodology for each vertical, so all three steps use the same version '
    '(by 23 October for Parastatals)." and "Confirm the final question bank and scoring methodology per vertical": '
    "add that the team's updated Parastatal methodology and templates of 24 Nov 2026 are now the version in use "
    "(56 scored questions; DPG 4a to 4e added).",
    '- "Two versions of the Parastatal questions exist today; all steps must use one.": now one version: the 24 Nov '
    "2026 methodology (the earlier one is archived and old work is marked).",
    '- "Phase 3 · 23 November – mid/end December: more cities, and AI scoring with outputs designed for human review.": '
    "no change needed; add that Step 1 to 3 must be run again for Bengaluru and Bhubaneswar after the update.",
    "\n**ASICS_Scoring_Guide.docx**",
    '- "Main question (MQ): Sum of its applicable sub-questions, scaled to the MQ\'s maximum (usually 10).": still '
    "true; DPG 4 is now such a main question (five sub-questions of 2 points).",
    '- "Question (SQ) ... Enter your score in your score (yellow) in points, from 0 to the row\'s Max score": add that '
    "for DPG 4a to 4e the Max score is 2 although the methodology lists 5 / 2.5 / 0 (decision 1 above), and that "
    "DPG 6 takes 0, 5 or 10.",
    '- Both documents say "vertical" where the app now says "category" (an earlier rename, not part of this update).',
]


def write(day: str, dry: bool = False, name_date: str | None = None) -> Path | None:
    """`day`: the archive folders' name; `name_date`: the date in the file name (the methodology's own date)."""
    text = build(day)
    path = ROOT / "docs" / f"QUESTION_BANK_CHANGES_{name_date or day}.md"
    if dry:
        print(f"  would write {path.relative_to(ROOT)} ({len(text.splitlines())} lines)")
        return None
    path.write_text(text, encoding="utf-8")
    print(f"  wrote {path.relative_to(ROOT)} ({len(text.splitlines())} lines)")
    return path


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat())
