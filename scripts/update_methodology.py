"""Update the app to the team's new methodology and scoring templates, in one repeatable command.

    uv run python scripts/update_methodology.py --from /path/to/updatedFiles --dry-run   # writes nothing
    uv run python scripts/update_methodology.py --from /path/to/updatedFiles --stage bank
    uv run python scripts/update_methodology.py --from /path/to/updatedFiles --stage report

The folder holds the team's five files (read only: nothing in it is ever changed):

    Parastatal_Questions Methodology <id>.xlsx   (sheet "Parastatal Methodology (DNU)")
    Parastatal_UPD_Template.xlsx   Parastatal_SC_Template.xlsx   Parastatal_DPG_Template.xlsx
    Parastatal_Consolidated_Scoring.xlsx

Stages (default: all, in this order):

  bank    1. check that all five files open;
          2. copy the methodology into docs/reference/;
          3. archive the current bank, templates and consolidated reference with git mv into folders
             named with the date (data/question_banks/archive/<date>/, scoring/2027/templates/archive/
             <date>/, docs/reference/archive/<date>/), nothing is deleted, and put the new templates and
             the consolidated workbook where the old ones were;
          4. rebuild the question bank from the methodology sheet (scripts/build_question_bank.py);
          5. compare the new bank with the new templates field by field. Any real difference STOPS the
             update (exit code 2): fix it or ask the programme team before going on.
  report  6. the free checks on the required-source table (scripts/check_required_sources.py);
          7. write docs/QUESTION_BANK_CHANGES_<methodology date>.md for the programme team.

--dry-run does the checks and prints what each stage would do; it writes and moves nothing.
No model call is made at any stage.
"""

import argparse
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_question_bank as builder  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from asics_agent import bank_builder as bb  # noqa: E402
from asics_agent.question_bank import load_question_bank  # noqa: E402

METHODOLOGY_SHEET = "Parastatal Methodology (DNU)"
TEMPLATES = ROOT / "scoring" / "2027" / "templates"
REFERENCE = ROOT / "docs" / "reference"
BANK = builder.DEFAULT_OUT
SECTIONS = ("UPD", "SC", "DPG")
TEMPLATE_NAMES = [f"Parastatal_{s}_Template.xlsx" for s in SECTIONS]
CONSOLIDATED = "Parastatal_Consolidated_Scoring.xlsx"


def find_files(folder: Path) -> dict[str, Path]:
    """The five files of the update by name; `~$` lock files are ignored."""
    found = {}
    for path in sorted(folder.glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        if "methodology" in path.name.lower():
            found["methodology"] = path
        elif path.name in TEMPLATE_NAMES or path.name == CONSOLIDATED:
            found[path.name] = path
    return found


def verify(files: dict[str, Path]) -> list[str]:
    """Open every file read-only; the list of problems (empty when all five open)."""
    problems = []
    wanted = ["methodology", *TEMPLATE_NAMES, CONSOLIDATED]
    for key in wanted:
        if key not in files:
            problems.append(f"{key}: not found in the folder")
            continue
        try:
            wb = load_workbook(files[key], read_only=True)
            names = wb.sheetnames
            wb.close()
            if key == "methodology" and METHODOLOGY_SHEET not in names:
                problems.append(f'{files[key].name}: no sheet named "{METHODOLOGY_SHEET}"')
        except Exception as e:  # report which file cannot be opened, and stop
            problems.append(f"{files[key].name}: cannot be opened ({type(e).__name__}: {e})")
    return problems


def tracked(path: Path) -> bool:
    return (
        subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(path)], cwd=ROOT, capture_output=True
        ).returncode
        == 0
    )


def archive(path: Path, folder: Path) -> Path:
    """Move `path` into `folder` (git mv when tracked); never overwrites an archived file."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / path.name
    n = 1
    while target.exists():
        target = folder / f"{path.stem}__{n}{path.suffix}"
        n += 1
    if tracked(path):
        subprocess.run(["git", "mv", str(path), str(target)], cwd=ROOT, check=True)
    else:
        shutil.move(path, target)
    return target


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def methodology_copy_name(source: Path) -> str:
    return source.name.replace(" ", "_")


def stage_bank(files: dict[str, Path], day: str, dry: bool) -> int:
    new_methodology = REFERENCE / methodology_copy_name(files["methodology"])
    plan = [
        f"copy {files['methodology'].name} -> {rel(new_methodology)}",
        *[
            f"git mv {rel(TEMPLATES / n)} -> {rel(TEMPLATES / 'archive' / day / n)}; "
            f"copy the new {n} to {rel(TEMPLATES / n)}"
            for n in TEMPLATE_NAMES
        ],
        f"git mv {rel(REFERENCE / CONSOLIDATED)} -> {rel(REFERENCE / 'archive' / day / CONSOLIDATED)}; "
        f"copy the new {CONSOLIDATED} to {rel(REFERENCE / CONSOLIDATED)}",
        f"archive {rel(BANK)} into {rel(BANK.parent / 'archive' / day)}/ and write the new bank",
    ]
    print(f"\n== Stage bank {'(dry run: nothing is written)' if dry else ''}")
    for line in plan:
        print(f"  - {line}")
    if dry:
        # the builder reads the team's files where they are, and compares with the NEW templates
        code = builder.main(
            [
                str(files["methodology"]),
                "--methodology-sheet",
                METHODOLOGY_SHEET,
                "--templates",
                *[str(files[n]) for n in TEMPLATE_NAMES],
                "--dry-run",
            ]
        )
        return code
    REFERENCE.mkdir(parents=True, exist_ok=True)
    shutil.copy2(files["methodology"], new_methodology)
    for name in TEMPLATE_NAMES:
        archive(TEMPLATES / name, TEMPLATES / "archive" / day)
        shutil.copy2(files[name], TEMPLATES / name)
    archive(REFERENCE / CONSOLIDATED, REFERENCE / "archive" / day)
    shutil.copy2(files[CONSOLIDATED], REFERENCE / CONSOLIDATED)
    print(
        "  templates and consolidated workbook swapped; old ones kept in the dated archive folders"
    )
    builder.main([str(new_methodology), "--methodology-sheet", METHODOLOGY_SHEET])
    return check_bank_against_templates()


def check_bank_against_templates() -> int:
    """The gate: 0 when the bank agrees with the templates in the repo, 2 when it does not."""
    questions, _ = load_question_bank(BANK)
    templates = [TEMPLATES / n for n in TEMPLATE_NAMES]
    fields, notes = bb.compare_fields_with_templates(
        questions, templates, bb.load_overrides(ROOT / "data" / "bank_text_overrides.yaml")
    )
    real = [d for d in fields if d.kind not in ("template placeholder", "team override")]
    print(
        f"\n== Gate: bank against the templates now in {rel(TEMPLATES)}: {len(real)} real "
        f"difference(s), {len(fields) - len(real)} placeholder cell(s), {len(notes)} note(s)"
    )
    for d in real:
        print(f"  DIFFERENCE {d.line()}")
    for n in notes:
        print(f"  NOTE {n}")
    if real or notes:
        print("STOP: the bank and the templates do not agree. Nothing after this stage was run.")
        return 2
    print("  the bank and the templates agree.")
    return 0


def methodology_date(files: dict[str, Path], fallback: str) -> str:
    """2026-11-24 from "... NC24112026.xlsx" (the date the team gave the methodology), else `fallback`."""
    m = re.search(r"NC(\d{2})(\d{2})(\d{4})", files["methodology"].name)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else fallback


def stage_report(day: str, dry: bool, name_date: str) -> int:
    print(f"\n== Stage report {'(dry run: nothing is written)' if dry else ''}")
    try:
        import check_required_sources as crs
        import methodology_report as mr
    except ImportError as e:  # these arrive with the later steps of the update
        print(f"  not available yet: {e}")
        return 0
    crs.main(["--sync", "--dry-run"] if dry else ["--sync"])
    mr.write(day, dry, name_date)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--from", dest="folder", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stage", choices=("all", "bank", "report"), default="all")
    ap.add_argument("--date", default=date.today().isoformat(), help="the archive folder name")
    args = ap.parse_args(argv)

    files = find_files(args.folder)
    problems = verify(files)
    if problems:
        print("The update stopped: a file is missing or cannot be opened.")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"Folder (read only): {args.folder}")
    for key, path in files.items():
        print(f"  {key}: {path.name}")
    code = 0
    if args.stage in ("all", "bank"):
        code = stage_bank(files, args.date, args.dry_run)
        if code:
            return code
    if args.stage in ("all", "report"):
        code = stage_report(args.date, args.dry_run, methodology_date(files, args.date))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
