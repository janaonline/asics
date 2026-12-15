"""What a file says about the run that made it: answer mode, question bank, cut-off, model, run id.

Two things live here:

* The "Run Info" sheet, the LAST sheet of a Sources or Phase2 workbook. It is for people to read. No reader
  of the app uses it, and `write_sheet` always puts it last. The AI template files get NO such sheet; their
  `.ai_info.json` sidecar carries the same fields (`fields_for_info`).
* The answer-mode helpers. A file made before the mode was recorded says "unknown", never "strict".
"""

import json
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

SHEET = "Run Info"
UNKNOWN = "unknown"
MIXED = "mixed"  # several files that were made in different modes
MODES = ("draft", "strict")

BANK_FILE, BANK_HASH, BANK_VERSION = (
    "Question bank file",
    "Question bank hash",
    "Question bank version",
)
MODE, CUTOFF, MODEL, RUN_ID, STEP, WRITTEN = (
    "Answer mode",
    "Law/Policy cut-off date",
    "Model",
    "Run id",
    "Step",
    "Written at",
)
NO_CUTOFF = "none"


# -- answer mode ---------------------------------------------------------------------------------------------
def norm_mode(value) -> str:
    """draft or strict as written; anything else (no key, blank, odd word) is "unknown"."""
    text = str(value or "").strip().lower()
    return text if text in (*MODES, MIXED) else UNKNOWN


def combine_modes(modes: list) -> str | None:
    """One mode for several files: the shared mode, "mixed" if they differ, None if there are none."""
    found = {norm_mode(m) for m in modes}
    if not found:
        return None
    return found.pop() if len(found) == 1 else MIXED


def mode_note(file_mode, current_mode, what: str = "This file") -> str | None:
    """A short warning when a file's mode is not the mode set now, else None."""
    file_mode, current = norm_mode(file_mode), norm_mode(current_mode)
    if file_mode == current and file_mode != UNKNOWN:
        return None
    if file_mode == UNKNOWN:
        return (
            f"{what} does not say which answer mode it was made in (unknown). "
            f"The setting now is {current}."
        )
    return f"{what} was made in {file_mode} mode, but the setting now is {current}."


def mode_warnings(step2_mode, step3_mode, current_mode) -> list[str]:
    """Plain warnings when Step 2's mode, Step 3's mode and the setting now do not all match.
    A side with no file (None) is left out."""
    notes: list[str] = []
    s2 = None if step2_mode is None else norm_mode(step2_mode)
    s3 = None if step3_mode is None else norm_mode(step3_mode)
    if s3 == MIXED:
        notes.append(
            "The Step 3 scoring files were made in different answer modes. Run Step 3 again for every section."
        )
        s3 = None
    if s2 is not None and s3 is not None and (s2 != s3 or s2 == UNKNOWN):
        notes.append(
            f"Step 2 was run in {s2} mode and Step 3 in {s3} mode. "
            "Run the older step again so both use the same mode."
        )
    if s2 is not None and (note := mode_note(s2, current_mode, "The Step 2 answers file")):
        notes.append(note)
    if s3 is not None and (note := mode_note(s3, current_mode, "The Step 3 scoring file")):
        notes.append(note)
    return notes


def modes_text(step2_mode, step3_mode, current_mode) -> str:
    """One line for the Compare Summary sheet and the eval row."""
    show = lambda m: "no file" if m is None else norm_mode(m)  # noqa: E731
    return f"Step 2: {show(step2_mode)}; Step 3: {show(step3_mode)}; setting now: {norm_mode(current_mode)}"


def step2_mode(answers_workbook) -> str | None:
    """The mode a Step 2 run recorded in its run_summary.json. None: no answers file."""
    if answers_workbook is None:
        return None
    try:
        data = json.loads((Path(answers_workbook).parent / "run_summary.json").read_text())
    except (OSError, ValueError):
        return UNKNOWN
    return norm_mode(data.get("answer_mode") if isinstance(data, dict) else None)


def step3_mode(info: dict | None) -> str | None:
    """The mode a Step 3 file's .ai_info.json recorded. None: no record at all."""
    if info is None:
        return None
    return norm_mode(info.get("answer_mode"))


# -- the fields --------------------------------------------------------------------------------------------
def fields_for_info(settings, bank_version=None) -> dict:
    """The run fields for a JSON record (.ai_info.json, sources_summary.json). `bank_version` is a
    bank_version.BankVersion or None."""
    from asics_agent.cutoff import cutoff_text

    out = {
        "answer_mode": norm_mode(getattr(settings, "answer_mode", "")),
        "law_cutoff": cutoff_text(settings),
    }
    if bank_version is not None:
        out["bank_version"] = bank_version.as_dict()
    return out


def rows_for(
    step: str, settings, bank_version, *, run_id: str = "", model: str = ""
) -> list[tuple[str, str]]:
    """The label/value rows of the Run Info sheet."""
    from asics_agent.cutoff import cutoff_text

    bank_file = (bank_version.source_file if bank_version else "") or Path(
        str(getattr(settings, "question_bank", "") or "")
    ).name
    return [
        (STEP, step),
        (BANK_FILE, bank_file or "unknown"),
        (BANK_HASH, bank_version.content_hash if bank_version else "unknown"),
        (BANK_VERSION, bank_version.version if bank_version else "unknown"),
        (MODE, norm_mode(getattr(settings, "answer_mode", ""))),
        (CUTOFF, cutoff_text(settings) or NO_CUTOFF),
        (MODEL, model or str(getattr(settings, "model", "") or "unknown")),
        (RUN_ID, run_id or "unknown"),
        (WRITTEN, datetime.now().isoformat(timespec="seconds")),
    ]


def write_sheet(wb: Workbook, rows: list[tuple[str, str]]) -> None:
    """Add (or replace) the Run Info sheet as the LAST sheet of `wb`."""
    if SHEET in wb.sheetnames:
        wb.remove(wb[SHEET])
    ws = wb.create_sheet(SHEET)  # appended: the last sheet
    ws.append(["Item", "Value"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for label, value in rows:
        ws.append([label, value])
    ws.append([])
    ws.append(
        [
            "About",
            "Facts about the run that made this file. The app does not read this sheet; do not edit it.",
        ]
    )
    for row in ws.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 70


def read_sheet(path) -> dict[str, str]:
    """The Run Info sheet of a workbook as {label: value} ({} when it has none)."""
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return {}
    try:
        if SHEET not in wb.sheetnames:
            return {}
        return {
            str(r[0]).strip(): str(r[1] or "").strip()
            for r in wb[SHEET].iter_rows(min_row=2, values_only=True)
            if r and r[0] and len(r) > 1
        }
    finally:
        wb.close()
