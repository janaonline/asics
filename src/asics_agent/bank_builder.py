"""Builds a question bank file from the team's question workbook.

The workbook has one sheet per section (UPD, SC, DPG). Sheets are found by name and columns by
their header text, never by position, so a new column, a moved column or a new question needs no
code change. Whatever the builder does not understand is listed and skipped, never guessed.
The bank file it writes is in the layout `question_bank.load_question_bank` reads, plus a
"Bank Info" sheet (see bank_version.py).
"""

import difflib
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from asics_agent.applicability import get_rules, match_rule
from asics_agent.bank_version import INFO_SHEET
from asics_agent.models import Parastatal, Question
from asics_agent.parastatal_types import PARASTATAL_TYPES, canonical_type, known_type

DEFAULT_SECTIONS = ("UPD", "SC", "DPG")  # the sheets that hold questions today (a setting)
BANK_SHEET = "Question Bank"
# A question code and nothing else: "UPD 1a", "SC-6b", "DPG5a", "DPG 5d " (not "DPG 3 - BDA")
CODE = re.compile(r"^\s*([A-Za-z]{2,6})[\s\-]*(\d+)\s*([A-Za-z]?)\s*$")
# Our column -> the names a source sheet may give it (first match wins; matched ignoring
# capitals, spaces and punctuation)
ALIASES = {
    "code": ["City-Systems Pillar", "Question Code", "Question ID", "Q No", "Code"],
    "question": ["Question", "Question Text"],
    "tag": ["Tag", "MQ_SQ", "MQ/SQ"],
    "max": ["Score / Max Score", "Max Score", "Max", "Maximum Score"],
    "level": ["Assessment Level", "Assessment level"],
    "unit": ["Unit of Assessment", "Unit"],
    "applicability": ["Applicability"],
    "methodology": ["Detailed Methodology", "Methodology"],
    "evidence": ["Evidence / Source Requirement", "Evidence", "Evidence / Source"],
    "slno": ["Sl. No.", "S_No", "Sl No", "S No"],
    "origin": ["Origin"],
    "rationale": ["Rationale"],
}
# What the bank file calls each (the names the loader requires)
BANK_HEADERS = {
    "slno": "Sl. No.",
    "code": "City-Systems Pillar",
    "question": "Question",
    "tag": "Tag",
    "max": "Score / Max Score",
    "level": "Assessment Level",
    "unit": "Unit of Assessment",
    "applicability": "Applicability",
    "methodology": "Detailed Methodology",
    "evidence": "Evidence / Source Requirement",
    "origin": "Origin",
    "rationale": "Rationale",
}
# Columns the team's scorers fill in; they are not part of the question bank
SCORER_COLUMNS = [
    "Chapter",
    "Provision",
    "Clause",
    "Page Number",
    "Score",
    "Scorer Comments (Why the score was given)",
    "Additional Comments",
    "Source Link",
]
IGNORED_SHEET_HINTS = ("DNU", "SUMMARY", "FINAL SCORING", "PILOT")


def _key(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _text(value) -> str:
    return "" if value is None else str(value).strip()


@dataclass
class SheetReport:
    sheet: str
    questions: int = 0
    data_rows: int = 0  # rows like "DPG 3 - BDA": scoring rows for one parastatal, not questions
    notes: list[str] = field(default_factory=list)
    not_copied: list[str] = field(default_factory=list)  # source columns left out


@dataclass
class BuildReport:
    source: Path
    sheets: list[SheetReport] = field(default_factory=list)
    not_understood: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    rows: list[tuple[str, str, list[dict]]] = field(default_factory=list)  # (sheet, section, rows)
    # Section sheets (UPD, SC, DPG) found next to the methodology sheet that no longer match it
    stale: list[str] = field(default_factory=list)
    stale_differences: int = 0  # field differences in all of them together
    overrides: list[str] = field(
        default_factory=list
    )  # the team's text overrides applied (load_overrides)

    @property
    def count(self) -> int:
        return sum(len(rows) for _, _, rows in self.rows)


def _find_header(ws: Worksheet) -> tuple[int, dict[str, int]] | None:
    """The header row (searched in the first rows) and {our field: column index}."""
    for r, row in enumerate(ws.iter_rows(min_row=1, max_row=15, values_only=True), start=1):
        keys = {_key(v): i for i, v in enumerate(row) if v is not None}
        cols = {}
        for name, names in ALIASES.items():
            found = next((keys[_key(n)] for n in names if _key(n) in keys), None)
            if found is not None:
                cols[name] = found
        if "code" in cols and "question" in cols:
            return r, cols
    return None


def _looks_like_questions(ws: Worksheet) -> bool:
    return _find_header(ws) is not None


def _read_sheet(
    ws: Worksheet, name: str, report: "BuildReport", rep: SheetReport, split: bool = False
):
    """The question rows of one sheet: (rows, section title, {code prefix: title}).

    `split`: the sheet holds several sections (the methodology sheet): the title row above each
    section is kept for its code prefix."""
    found = _find_header(ws)
    if found is None:
        report.not_understood.append(
            f'Sheet "{name}": no header row with the question code and Question columns.'
        )
        return [], "", {}
    header_row, cols = found
    headers = [
        _text(c)
        for c in next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
    ]
    used = {i for i in cols.values()}
    for i, h in enumerate(headers):
        if h and i not in used:
            rep.not_copied.append(h)
    section_name, rows, seen, titles, pending = "", [], {}, {}, ""
    for r, row in enumerate(
        ws.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1
    ):

        def get(field, row=row, cols=cols):
            i = cols.get(field)
            return row[i] if i is not None and i < len(row) else None

        raw = _text(get("code"))
        text = _text(get("question"))
        if not raw and not text:
            if any(row):  # a section title row, e.g. "...(UPD)"
                title = next((_text(v) for v in row if _text(v)), "")
                if not section_name:
                    section_name = title
                pending = title
            continue
        match = CODE.match(raw)
        if not match:
            if text:
                report.not_understood.append(
                    f'Sheet "{name}" row {r}: has question text but the code "{raw}" is not '
                    "a question code, so it was not copied."
                )
            elif raw:
                if not section_name and re.fullmatch(r"[A-Za-z]{2,6}", raw):
                    # the pillar row ("SC", "UPD"): its first cell may name the section
                    title = _text(row[0])
                    section_name = title if title and title != raw else section_name
                else:
                    rep.data_rows += 1
            continue
        if not text:
            rep.data_rows += 1  # "DPG 5c" repeated without text: a parastatal's row
            continue
        if raw in seen:
            report.not_understood.append(
                f'Sheet "{name}" row {r}: the code "{raw}" is used again (first on row '
                f"{seen[raw]}); the second was not copied."
            )
            continue
        seen[raw] = r
        tag = _text(get("tag")).upper()
        if tag not in ("MQ", "SQ", ""):
            rep.notes.append(f'{raw}: the Tag is "{tag}" (not MQ or SQ); copied as it is.')
        if not tag:
            rep.notes.append(
                f"{raw}: no Tag in the source (the loader works it out from the code)."
            )
        if _text(get("unit")).upper() in ("MQ", "SQ"):
            rep.notes.append(
                f'{raw}: the Unit of Assessment says "{_text(get("unit"))}", which looks like a Tag; copied as it is.'
            )
        if get("max") in (None, ""):
            rep.notes.append(f"{raw}: no max score in the source (it stays unscored).")
        if split and pending:
            titles.setdefault(match.group(1).upper(), pending)
        rows.append(
            {
                "slno": get("slno"),
                "code": raw,
                "question": get("question"),
                "tag": get("tag"),
                "max": get("max"),
                "level": get("level"),
                "unit": get("unit"),
                "applicability": get("applicability"),
                "methodology": get("methodology"),
                "evidence": get("evidence"),
                "origin": None,  # the source has none: never invented
                "rationale": None,
            }
        )
        rep.questions += 1
    return rows, section_name, titles


FIELDS = ("question", "tag", "max", "level", "unit", "applicability", "methodology", "evidence")


def _code_id(raw) -> str:
    m = CODE.match(_text(raw))
    return f"{m.group(1).upper()} {m.group(2)}{m.group(3).lower()}" if m else _text(raw)


def _same_value(field: str, a, b) -> bool:
    if field == "max":
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return not _text(a) and not _text(b)
    return re.sub(r"\s+", " ", _text(a)).casefold() == re.sub(r"\s+", " ", _text(b)).casefold()


def field_differences(
    a_rows: list[dict], b_rows: list[dict]
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """([(question id, field)] that differ, ids only in a, ids only in b) for two lists of source rows."""
    a = {_code_id(r["code"]): r for r in a_rows}
    b = {_code_id(r["code"]): r for r in b_rows}
    diffs = [(k, f) for k in a if k in b for f in FIELDS if not _same_value(f, a[k][f], b[k][f])]
    return diffs, sorted(set(a) - set(b)), sorted(set(b) - set(a))


def read_source(
    source: Path, sections=DEFAULT_SECTIONS, methodology_sheet: str | None = None
) -> BuildReport:
    """Read the question rows of the team's workbook.

    By default each section has its own sheet (UPD, SC, DPG). With `methodology_sheet` the
    questions of every section are read from that one sheet (the team's "Parastatal Methodology
    (DNU)" sheet) and split by code prefix; section sheets next to it are NOT used, and each one
    that no longer matches is listed in `report.stale` with its number of field differences."""
    report = BuildReport(source)
    wb = load_workbook(source, data_only=True)
    wanted = {s.upper(): s for s in sections}
    by_name = {ws.title.strip().upper(): ws for ws in wb.worksheets}
    if methodology_sheet:
        return _read_methodology_sheet(report, wb, by_name, wanted, methodology_sheet)
    for sheet_code in wanted:
        if sheet_code not in by_name:
            report.not_understood.append(
                f'There is no sheet named "{wanted[sheet_code]}" in {source.name}; '
                "its questions are not in the bank."
            )
    for ws in wb.worksheets:
        name = ws.title.strip()
        if name.upper() not in wanted:
            if ws.sheet_state != "visible":
                report.ignored.append(f'"{name}": hidden sheet, not read.')
            elif any(h in name.upper() for h in IGNORED_SHEET_HINTS):
                report.ignored.append(f'"{name}": not a question sheet (by its name), not read.')
            elif _looks_like_questions(ws):
                report.not_understood.append(
                    f'Sheet "{name}" has question columns but is not one of the sections '
                    f"({', '.join(sections)}); not read. Add it to the section list to include it."
                )
            else:
                report.ignored.append(f'"{name}": not a question sheet, not read.')
            continue
        rep = SheetReport(name)
        report.sheets.append(rep)
        rows, section_name, _ = _read_sheet(ws, name, report, rep)
        if not rows and _find_header(ws) is None:
            continue
        prefix = {CODE.match(r["code"]).group(1).upper() for r in rows}
        if prefix and prefix != {name.upper()}:
            rep.notes.append(
                f"codes start with {', '.join(sorted(prefix))}, not the sheet name {name}."
            )
        report.rows.append((name, section_name or name, rows))
    return report


def _read_methodology_sheet(report, wb, by_name, wanted, sheet_name) -> BuildReport:
    ws = by_name.get(sheet_name.strip().upper())
    if ws is None:
        report.not_understood.append(
            f'There is no sheet named "{sheet_name}" in {report.source.name}; nothing was read.'
        )
        return report
    rep = SheetReport(ws.title.strip())
    report.sheets.append(rep)
    rows, _, titles = _read_sheet(ws, ws.title.strip(), report, rep, split=True)
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(CODE.match(r["code"]).group(1).upper(), []).append(r)
    for prefix, group in grouped.items():
        if prefix not in wanted:
            report.not_understood.append(
                f'{len(group)} question(s) with codes starting "{prefix}" in "{ws.title.strip()}" are not in '
                f"the section list ({', '.join(wanted.values())}); not read."
            )
            continue
        report.rows.append((prefix, titles.get(prefix) or prefix, group))
    for prefix in wanted:
        if prefix not in grouped:
            report.not_understood.append(f'The methodology sheet has no "{prefix}" questions.')
    # the section sheets that sit next to it: not used, but say if they have drifted
    for name, ws2 in by_name.items():
        if name not in wanted or ws2 is ws:
            continue
        rep2 = SheetReport(ws2.title.strip())
        scratch = BuildReport(report.source)
        other, _, _ = _read_sheet(ws2, ws2.title.strip(), scratch, rep2)
        mine = [r for r in rows if CODE.match(r["code"]).group(1).upper() == name]
        diffs, only_other, only_mine = field_differences(other, mine)
        count = len(diffs) + len(only_other) + len(only_mine)
        report.stale_differences += count
        if count:
            report.stale.append(
                f'Sheet "{ws2.title.strip()}" next to "{ws.title.strip()}" is STALE: {len(diffs)} field '
                f"difference(s) in {len({k for k, _ in diffs})} question(s), {len(only_mine)} question(s) only "
                f"in the methodology sheet, {len(only_other)} only in the stale sheet. It was not used."
            )
        else:
            report.stale.append(f'Sheet "{ws2.title.strip()}" matches the methodology sheet.')
    for name in wanted:
        if name not in by_name:
            report.stale.append(
                f'There is no "{wanted[name]}" sheet next to the methodology sheet (not needed).'
            )
    return report


def load_overrides(path: Path | None) -> dict[str, dict]:
    """{question id: {field: {"set": text} | {"replace": {old: new}}}} from the team's text overrides file."""
    import yaml

    if path is None or not Path(path).exists():
        return {}
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = {}
    for code, fields in (data.get("overrides") or {}).items():
        out[_code_id(code)] = {
            k: v for k, v in (fields or {}).items() if k in FIELDS and isinstance(v, dict)
        }
    return out


def apply_overrides(report: "BuildReport", overrides: dict[str, dict]) -> list[str]:
    """Apply the team's overrides to the rows read from the workbook. Returns one plain line per change (and
    per override that matched nothing); the lines are also kept in `report.overrides`."""
    done = []
    seen = set()
    for _, _, rows in report.rows:
        for row in rows:
            code = _code_id(row["code"])
            for fname, rule in overrides.get(code, {}).items():
                before = _text(row[fname])
                if "set" in rule:
                    after = str(rule["set"])
                else:
                    after = before
                    for old, new in (rule.get("replace") or {}).items():
                        after = after.replace(str(old), str(new))
                seen.add((code, fname))
                if after != before:
                    row[fname] = after
                    done.append(
                        f"{code} {fname}: changed by the team override ({_short(before)} -> {_short(after)})"
                    )
    for code, fields in overrides.items():
        for fname in fields:
            if (code, fname) not in seen:
                done.append(
                    f"{code} {fname}: the override matched no question (is the code in the workbook?)"
                )
    report.overrides = done
    return done


def _short(text: str, n: int = 70) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return (text[: n - 1] + "…") if len(text) > n else (text or "(empty)")


def write_bank(
    report: BuildReport,
    path: Path,
    digest: str = "",
    sha: str = "",
    names: dict[str, str] | None = None,
) -> Path:
    """Write the bank file: a "Question Bank" sheet the loader reads, and a "Bank Info" sheet."""
    wb = Workbook()
    ws = wb.active
    ws.title = BANK_SHEET
    ws.append([BANK_HEADERS[f] for f in BANK_HEADERS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    sheet_names = [sheet for sheet, _, _ in report.rows]
    for code, section, rows in report.rows:
        if section.strip().upper() == code.upper() and names and names.get(code.upper()):
            section = names[code.upper()]  # the source doesn't name the section: keep the old name
        has_code = re.search(rf"\({re.escape(code.upper())}\)", section)
        title = section if has_code else f"{section} ({code.upper()})"
        ws.append([title])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        for row in rows:
            ws.append([row[f] for f in BANK_HEADERS])
    info = wb.create_sheet(INFO_SHEET)
    info.append(["Source file", report.source.name])
    info.append(["Source SHA-256", sha])
    info.append(["Built at", date.today().isoformat()])
    info.append(["Built by", "scripts/build_question_bank.py"])
    info.append(["Sections", ", ".join(sheet_names)])
    info.append(["Questions", report.count])
    info.append(["Content hash", digest])
    info.column_dimensions["A"].width = 18
    info.column_dimensions["B"].width = 80
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# -- what changed against the previous bank ----------------------------------------------------
@dataclass
class BankDiff:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    text_changed: list[str] = field(default_factory=list)
    different_question: list[str] = field(default_factory=list)  # text changed a lot
    max_changed: list[tuple[str, object, object]] = field(default_factory=list)
    applicability_changed: list[tuple[str, str, str]] = field(default_factory=list)
    tag_changed: list[tuple[str, str, str]] = field(default_factory=list)
    other_changed: list[str] = field(default_factory=list)  # methodology/evidence/level/unit


def diff_banks(old: dict[str, Question], new: dict[str, Question]) -> BankDiff:
    d = BankDiff()
    d.added = sorted(set(new) - set(old))
    d.removed = sorted(set(old) - set(new))
    for code in sorted(set(old) & set(new)):
        a, b = old[code], new[code]
        if a.text != b.text:
            d.text_changed.append(code)
            if difflib.SequenceMatcher(None, a.text.lower(), b.text.lower()).ratio() < 0.5:
                d.different_question.append(code)
        if a.max_score != b.max_score:
            d.max_changed.append((code, a.max_score, b.max_score))
        if a.applicability.strip() != b.applicability.strip():
            d.applicability_changed.append((code, a.applicability, b.applicability))
        if a.tag != b.tag:
            d.tag_changed.append((code, a.tag, b.tag))
        if (a.methodology, a.evidence_requirement, a.assessment_level, a.unit) != (
            b.methodology,
            b.evidence_requirement,
            b.assessment_level,
            b.unit,
        ):
            d.other_changed.append(code)
    return d


# -- who each question applies to --------------------------------------------------------------
def applicability_table(questions: dict[str, Question]) -> list[dict]:
    """One row per question: 'Y'/'N' for each parastatal type, or 'if <flag>' for a question that
    depends on a Yes/No flag; None when the wording is not recognised."""
    rows = []
    for q in questions.values():
        rule = match_rule(q.applicability, q.id)
        row = {"code": q.id, "applicability": q.applicability.strip(), "rule": None, "types": {}}
        if rule is not None:
            row["rule"] = rule.describe() + (" (assumed, please confirm)" if rule.confirm else "")
        for t in PARASTATAL_TYPES:
            if rule is None:
                row["types"][t.code] = "?"
            elif rule.kind == "flag":
                row["types"][t.code] = f"if {rule.value}"
            else:
                person = Parastatal(id="X", name="X", type=t.code)
                row["types"][t.code] = "Y" if rule.test(person) else "N"
        rows.append(row)
    return rows


def read_template_index(path: Path) -> dict[str, dict[str, str]]:
    """{question code: {type code: 'Y'|'N'}} from a template's Question_Index sheet.

    The sheet is found by name, its header row by the "Question Code" text, and a type column by a
    header that names a parastatal type (new or old name)."""
    wb = load_workbook(path, read_only=True, data_only=True)
    name = next((n for n in wb.sheetnames if _key(n) == "questionindex"), None)
    if name is None:
        return {}
    rows = list(wb[name].iter_rows(values_only=True))
    header_at = next(
        (i for i, r in enumerate(rows[:20]) if any(_key(c) == "questioncode" for c in r)), None
    )
    if header_at is None:
        return {}
    header = rows[header_at]
    code_col = next(i for i, c in enumerate(header) if _key(c) == "questioncode")
    type_cols = {
        i: canonical_type(_text(c))
        for i, c in enumerate(header)
        if _text(c)
        and known_type(_text(c))
        and canonical_type(_text(c)) in {t.code for t in PARASTATAL_TYPES}
    }
    out = {}
    for row in rows[header_at + 1 :]:
        code = _text(row[code_col]) if code_col < len(row) else ""
        m = CODE.match(code)
        if not m:
            continue
        key = f"{m.group(1).upper()} {m.group(2)}{m.group(3).lower()}"
        out[key] = {t: _text(row[i]).upper() for i, t in type_cols.items() if i < len(row)}
    return out


def compare_with_templates(
    questions: dict[str, Question], templates: list[Path]
) -> tuple[list[str], list[str]]:
    """Lines listing every difference between the rules and the templates' Question_Index, and
    notes about what could not be compared."""
    differences, notes = [], []
    table = {r["code"]: r for r in applicability_table(questions)}
    for path in templates:
        try:
            index = read_template_index(path)
        except Exception as e:
            notes.append(f"{path.name}: could not be read ({e}).")
            continue
        if not index:
            notes.append(f"{path.name}: no Question_Index sheet found.")
            continue
        types = sorted({t for v in index.values() for t in v})
        missing = [t.code for t in PARASTATAL_TYPES if t.code not in types]
        if missing:
            notes.append(f"{path.name}: has no column for {', '.join(missing)}; not compared.")
        for code, flags in index.items():
            row = table.get(code)
            if row is None:
                differences.append(f"{path.name}: {code} is in the template but not in the bank.")
                continue
            for t, template_says in flags.items():
                ours = row["types"].get(t)
                if ours == template_says:
                    continue
                differences.append(
                    f"{path.name}: {code} for {t}: rules say {ours}"
                    + (f" ({row['rule']})" if ours and ours.startswith("if ") else "")
                    + f", template says {template_says}."
                )
        for code in sorted(set(table) - set(index)):
            if code.split(" ")[0] == next(iter(index)).split(" ")[0]:
                differences.append(f"{path.name}: {code} is in the bank but not in the template.")
    return differences, notes


# -- field by field against the templates ------------------------------------------------------
_SHEET_LABELS = {
    "question": "question",
    "tag": "tag",
    "maxscore": "max",
    "assessmentlevel": "level",
    "applicabilitysource": "applicability",
    "detailedmethodology": "methodology",
    "evidencesourcerequirement": "evidence",
}
# What the templates write where the source had nothing (the bank keeps it empty)
_PLACEHOLDERS = (
    "not provided in the source workbook",
    "see sub-indicators",
    "(sum of sub-questions)",
)


@dataclass
class FieldDifference:
    template: str
    code: str
    place: str  # "question sheet" | "Question_Index"
    field: str
    bank: str
    in_template: str
    kind: str = "different"  # different | only capitals | template placeholder

    def line(self) -> str:
        return (
            f"{self.template}: {self.code} [{self.place}] {self.field}: "
            f'bank "{self.bank[:70]}" vs template "{self.in_template[:70]}"'
            + (f" ({self.kind})" if self.kind != "different" else "")
        )


def _norm(text) -> str:
    return re.sub(r"\s+", " ", _text(text)).strip()


def _classify(field: str, ours, theirs) -> str | None:
    """None when equal; else "different", "only capitals" or "template placeholder"."""
    if field == "max":
        try:
            return None if float(ours) == float(theirs) else "different"
        except (TypeError, ValueError):
            return None if not _text(ours) and not _text(theirs) else "different"
    a, b = _norm(ours), _norm(theirs)
    if a == b:
        return None
    if a.casefold() == b.casefold():
        return "only capitals"
    if not a and b.casefold().rstrip(".") in _PLACEHOLDERS:
        return "template placeholder"
    return "different"


def read_template_sheets(path: Path) -> dict[str, dict]:
    """{question id: {field: value}} from the top rows of each question sheet of a template."""
    wb = load_workbook(path, read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        values = {}
        first = None
        for r, row in enumerate(ws.iter_rows(min_row=1, max_row=12, values_only=True)):
            if r == 0:
                first = row
                if _key(row[0] if row else None) != "questioncode":
                    break
            for i, cell in enumerate(row[:-1]):
                key = _SHEET_LABELS.get(_key(cell))
                if key and key not in values:
                    values[key] = row[i + 1]
        if first is None or _key(first[0] if first else None) != "questioncode" or len(first) < 2:
            continue
        out[_code_id(first[1])] = values
    return out


def read_template_index_fields(path: Path) -> dict[str, dict]:
    """{question id: {field: value}} from a template's Question_Index (found by header text)."""
    wb = load_workbook(path, read_only=True, data_only=True)
    name = next((n for n in wb.sheetnames if _key(n) == "questionindex"), None)
    if name is None:
        return {}
    rows = list(wb[name].iter_rows(values_only=True))
    at = next(
        (i for i, r in enumerate(rows[:20]) if any(_key(c) == "questioncode" for c in r)), None
    )
    if at is None:
        return {}
    cols = {}
    for i, c in enumerate(rows[at]):
        k = _key(c)
        for prefix, fname in (
            ("questioncode", "code"),
            ("tag", "tag"),
            ("questionassource", "question"),
            ("maxscore", "max"),
            ("assessmentlevel", "level"),
            ("unitofassessment", "unit"),
            ("applicabilitysource", "applicability"),
        ):
            if k.startswith(prefix) and fname not in cols:
                cols[fname] = i
    out = {}
    for row in rows[at + 1 :]:
        raw = _text(row[cols["code"]]) if cols["code"] < len(row) else ""
        if CODE.match(raw):
            out[_code_id(raw)] = {f: row[i] if i < len(row) else None for f, i in cols.items()}
    return out


def compare_fields_with_templates(
    questions: dict[str, Question], templates: list[Path], overrides: dict[str, dict] | None = None
) -> tuple[list[FieldDifference], list[str]]:
    """Every difference between the bank and each template, field by field: the question sheets
    (question, tag, Max Score, level, applicability, methodology, evidence) and the Question_Index
    (question, tag, Max Score, level, unit, applicability). Also the questions a template has no
    sheet for, and sheets for questions the bank does not have. Returns (differences, notes)."""
    diffs, notes = [], []
    mine = {
        "question": "text",
        "tag": "tag",
        "max": "max_score",
        "level": "assessment_level",
        "unit": "unit",
        "applicability": "applicability",
        "methodology": "methodology",
        "evidence": "evidence_requirement",
    }
    for path in templates:
        try:
            sheets, index = read_template_sheets(path), read_template_index_fields(path)
        except Exception as e:  # one unreadable template never hides the others
            notes.append(f"{path.name}: could not be read ({e}).")
            continue
        section = next(iter(index or sheets), "").split(" ")[0]
        leaves = {
            q.id for q in questions.values() if q.pillar.upper() == section and not q.is_rollup
        }
        for code in sorted(leaves - set(sheets)):
            notes.append(
                f"{path.name}: the bank has {code} (answerable) but the template has no sheet for it."
            )
        for code in sorted(set(sheets) - set(questions)):
            notes.append(f"{path.name}: sheet {code} is not a question in the bank.")
        for code in sorted((set(sheets) & set(questions)) - leaves):
            notes.append(
                f"{path.name}: sheet {code} is a roll-up in the bank (it has sub-questions)."
            )
        for where, table in (("question sheet", sheets), ("Question_Index", index)):
            for code, values in table.items():
                q = questions.get(code)
                if q is None:
                    if where == "Question_Index":
                        notes.append(
                            f"{path.name}: Question_Index has {code}, which is not in the bank."
                        )
                    continue
                for name, value in values.items():
                    if name not in mine:
                        continue
                    kind = _classify(name, getattr(q, mine[name]), value)
                    if kind and name in (overrides or {}).get(code, {}):
                        kind = "team override"  # the programme team's own wording, on purpose
                    if kind:
                        diffs.append(
                            FieldDifference(
                                path.name,
                                code,
                                where,
                                name,
                                _text(getattr(q, mine[name])),
                                _text(value),
                                kind,
                            )
                        )
        for code in sorted(
            {q.id for q in questions.values() if q.pillar.upper() == section} - set(index)
        ):
            notes.append(
                f"{path.name}: {code} is in the bank but not in the template's Question_Index."
            )
    return diffs, notes


def unrecognised_applicability(questions: dict[str, Question]) -> list[str]:
    return [
        f'{q.raw_id}: "{q.applicability.strip()}"'
        for q in questions.values()
        if match_rule(q.applicability, q.id) is None
    ] + [f"(rules file) {p}" for p in get_rules().problems]
