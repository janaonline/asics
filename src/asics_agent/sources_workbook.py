"""The Sources workbook: one per city, the controlled list of parastatals and citations.

Step 1 (Find sources) writes it; the research team reviews and adds to it in Excel; Step 2
(Answer questions) answers ONLY from the rows it marks "Use for answers? = Yes".

Re-running Step 1 keeps the team's work: their Include / Use-for-answers decisions, their
own rows, and the "Your Notes" columns. The previous version is copied to history/ first.
"""

import hashlib
import re
import shutil
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

from asics_agent import run_info as run_info_mod
from asics_agent.cities import FLAGS, TYPE_LABELS, TYPES, YES
from asics_agent.links.manual import apply_saved_copies
from asics_agent.models import ALL_PARASTATALS, Issue, Parastatal, Question, Source, WebsiteCheck
from asics_agent.parastatal_types import ULG_TYPE_LABEL, canonical_type, known_type
from asics_agent.workbook import (
    _FILLS,
    _HEADER_FILL,
    Link,
    _add_dropdown,
    _new_sheet,
    _norm,
    _saved_copy,
    _write_issue_sheets,
    _write_rows,
    canonical_header,
    relabel_unit,
    unit_sheet,
)

PARASTATALS_SHEET, CITATIONS_SHEET, COVERAGE_SHEET = "Parastatals", "Citation Sheet", "Coverage"
HUMAN_VERIFIED = "Human-Verified?"  # the last column the research team fills in
COPY_TYPE = "Copy Type"  # the last column of the Citation Sheet: how the saved copy was obtained
COPY_CHECKED = "Copy Checked?"  # optional, after Copy Type: a person checked a "check transcription" copy
COPY_TYPE_GUIDE = (
    "\nCopy Type (the last column, written by the app): how the saved copy was obtained: plain HTTP, "
    "browser-rendered (a page drawn by JavaScript), certificate not verified (an official site whose "
    "security certificate could not be checked), ARCHIVED <date> (a copy from the Wayback Machine: it can "
    "support a finding but never a zero, a required source or a complete crawl; check the live page), "
    "stale archive (too old to use) or saved by team (your own saved copy). The app rewrites this "
    "column each run; write your own remarks in Your Notes."
)
COPY_CHECKED_GUIDE = (
    "\nCopy Checked? (optional, after Copy Type): set it to Yes when you have compared a copy marked "
    "\"check transcription\" (a scan Claude read, where pages or section numbers look dropped) with the "
    "original and the text is complete. That copy may then support a zero. It clears nothing else: an "
    "archived copy, a partial scan or a scan still being read still cannot. The app reads this column and "
    "never writes it, but it keeps what you typed; if the document is read again, check it again."
)
HUMAN_VERIFIED_GUIDE = (
    "\nHuman-Verified? (the last column): set it to Yes for a source a person has already "
    "checked. The app still opens it, and the AI still has to quote it word for word: the mark "
    "never replaces the quote. The AI looks at such a source first, and an answer that rests on "
    'it shows the status "Answered — Human-Verified Source". The app never clears this mark, and '
    "if the app cannot open the link it asks you (Needs Attention) to save a copy by hand."
)

PARASTATAL_COLUMNS = [
    ("Parastatal ID", []),
    ("Parastatal Name", []),
    ("Type", []),
    ("Include?", []),
    ("Found By", []),
    ("Why Included", []),
    ("Official Website", []),
    ("Website Check", []),
    ("Other Websites Checked", []),
    ("Governing Act", []),
    ("Current Status", []),
    *[(label, []) for label in FLAGS],
    ("Notes", []),
    ("Your Notes", []),
    ("Website Status", []),  # last, so older workbooks (without it) still load
]
CITATION_COLUMNS = [
    ("Citation ID", []),
    ("Parastatal", []),
    ("Source Title", []),
    ("Source Type", []),
    ("Official URL", []),
    ("Saved Copy", []),
    ("What This Source Is Useful For", []),
    ("Question IDs", []),
    ("Use for Answers?", []),
    ("Verification Status", []),
    ("Accessibility", []),
    ("Current/Active Status", []),
    ("Authority Score", []),
    ("Found By", []),
    ("Notes", []),
    ("Your Notes", []),
    ("Last Checked", []),
    # When the cited text or version took effect (or its "amended up to" date), and whether that is
    # on or before the Law/Policy cut-off. Optional on read: older sheets don't have them.
    ("Effective / As-of Date", []),
    ("Cut-off Check", []),
    # A person has already checked this source ("Yes", else blank). Optional on read: older sheets
    # don't have it.
    (HUMAN_VERIFIED, []),
    # How the saved copy was obtained (links/marks.py). Always the last column. Optional on read: older
    # sheets don't have it; the app writes it, so a team edit of the cell is not an input to anything.
    (COPY_TYPE, []),
]
COVERAGE_COLUMNS = [
    ("Parastatal", []),
    ("Question ID", []),
    ("Question", []),
    ("Citations", []),
    ("Coverage", []),
]

GUIDE = [
    ("Sources for {city}", ""),
    ("", ""),
    (
        "What this is",
        "The list of parastatals and sources for {city}. Step 2 (Answer "
        'questions) uses ONLY the Citation Sheet rows marked "Use for Answers? = Yes", so this '
        "workbook controls exactly what the answers can rely on.",
    ),
    (
        "1. Parastatals sheet",
        "Check each parastatal the agent found. Set Include? to No to "
        "leave one out. Rows whose Why Included starts with NEEDS REVIEW were found but not "
        "ticked (Include? = No) because the agent couldn't decide a test: set Include? to Yes "
        "to research one. To add one it missed, add a row with its ID, name and Type; leave Found "
        "By empty. The Website Check column explains how much the official website can be "
        "trusted, point by point. Website Status (the last column) is 'confirmed' when our check "
        "found the agency's name on the site and the address is a government one (or a "
        "government page links to it); otherwise it is 'proposed': open the site and, if it is "
        "the agency's own, set the cell to confirmed.",
    ),
    (
        "2. Citation Sheet",
        "Open each link (or its saved copy). Set Use for Answers? to No for "
        "anything unsuitable. To add a source you know, add a row: Parastatal (an ID from the "
        'Parastatals sheet, or "All parastatals"), Source Title, Official URL and What This '
        "Source Is Useful For. Leave Citation ID empty; it is filled in next time. Your links are "
        "opened and checked the same way as the agent's.\n"
        'If a link shows "Human Verification Required" (many government websites block '
        "automated tools), open it in your browser and save the page or PDF as "
        "evidence/manual/<Citation ID>.pdf (or .html or .txt), for example "
        "evidence/manual/BWSSB-07.pdf, in this city's folder. Then set Use for Answers? to Yes "
        "and run Step 1 again (or Step 2). The tool reads your saved copy, and Needs Attention "
        "says if it can't be used.\n"
        'Effective / As-of Date is when the cited text or version took effect, or its "amended up '
        'to" date; it is not the page\'s "last updated" date. Cut-off Check says whether that is '
        "on or before the Law/Policy cut-off: ok, later, unknown or Bill-draft. A later or Bill-draft "
        "source is not used for Law/Policy questions (it can still be used for Implementation "
        "questions); an unknown one is used with a CONFIRM note. You can correct both columns."
        + HUMAN_VERIFIED_GUIDE
        + COPY_TYPE_GUIDE
        + COPY_CHECKED_GUIDE,
    ),
    (
        "3. Coverage sheet",
        "Shows which questions have at least one source. Questions marked "
        '"No source yet" will be answered "Insufficient Evidence" unless you add a source.',
    ),
    ("Your Notes", "Write anything in the Your Notes columns; they are never overwritten."),
    ("When you're done", "Save and close this file, then run Step 2 (Answer questions)."),
]

GUIDE_ULG = [
    ("Sources for {city}", ""),
    ("", ""),
    (
        "What this is",
        "The city's ULG (urban local government) and the sources for {city}. Step 2 (Answer "
        'questions) uses ONLY the Citation Sheet rows marked "Use for Answers? = Yes", so this '
        "workbook controls exactly what the answers can rely on.",
    ),
    (
        "1. ULG sheet",
        "The city's ULG: its Act, its official website and how far that website can be "
        "trusted, point by point (the Website Check column). Each ULG question is answered once "
        "per city.",
    ),
    (
        GUIDE[4][0],
        GUIDE[4][1]
        .replace(HUMAN_VERIFIED_GUIDE, "")  # the mark is used for Parastatal only today
        .replace(
            'Parastatal (an ID from the Parastatals sheet, or "All parastatals")',
            "ULG (the ID on the ULG sheet)",
        ),
    ),
    GUIDE[5],
    GUIDE[6],
    GUIDE[7],
]


def workspace_for(outputs_dir: Path, city_name: str) -> Path:
    return outputs_dir / "cities" / re.sub(r"[^\w\- ]", "", city_name).strip()


def sources_path(workspace: Path, city_name: str) -> Path:
    return workspace / f"ASICS_{city_name.replace(' ', '_')}_Sources.xlsx"


def evidence_paths(cache_dir: Path, url: str) -> tuple[str | None, str | None]:
    """The saved text and copy of a source (see links/accessibility.py naming)."""
    stem = hashlib.sha1(url.encode()).hexdigest()[:16]
    text = cache_dir / f"{stem}.txt"
    copy = next(
        (
            cache_dir / f"{stem}{ext}"
            for ext in (".pdf", ".html")
            if (cache_dir / f"{stem}{ext}").exists()
        ),
        None,
    )
    return (str(text) if text.exists() else None), (str(copy) if copy else None)


def assign_citation_ids(sources: list[Source]) -> None:
    """Give every source without one a stable ID like "BWSSB-07"."""
    used: dict[str, int] = {}
    for s in sources:
        if match := re.fullmatch(r"(.+)-(\d+)", s.citation_id or ""):
            used[match.group(1)] = max(used.get(match.group(1), 0), int(match.group(2)))
    for s in sources:
        if not s.citation_id:
            prefix = "ALL" if s.parastatal_id == ALL_PARASTATALS else s.parastatal_id
            used[prefix] = used.get(prefix, 0) + 1
            s.citation_id = f"{prefix}-{used[prefix]:02d}"


def _yes(value) -> bool:
    return str(value or "").strip().lower() in YES


def _cell_url(cell) -> str:
    if cell.hyperlink and str(cell.hyperlink.target or "").startswith("http"):
        return cell.hyperlink.target
    value = str(cell.value or "").strip()
    return value if value.startswith("http") else ""


def _rows(ws):
    header = {_norm(canonical_header(c.value)): i for i, c in enumerate(ws[1]) if c.value}
    for row_no, row in enumerate(ws.iter_rows(min_row=2), start=2):

        def get(name, _row=row):
            i = header.get(_norm(name))
            return "" if i is None or _row[i].value is None else str(_row[i].value).strip()

        def url(name, _row=row):
            i = header.get(_norm(name))
            return "" if i is None else _cell_url(_row[i])

        if any(c.value not in (None, "") for c in row):
            yield row_no, get, url


_CHECK = re.compile(
    r"^(\d+)/100 \((Official|Probably official|Not confirmed)\)(?::\s*(.*))?$", re.S
)


def _check(url: str, summary: str) -> WebsiteCheck | None:
    """A website check as the workbook shows it ("80/100 (Official): reasons"), read back."""
    match = _CHECK.match((summary or "").strip())
    if not url or not match:
        return None
    reasons = [r for r in (match.group(3) or "").split("; ") if r]
    return WebsiteCheck(url=url, score=int(match.group(1)), band=match.group(2), reasons=reasons)


def _read_status(url: str, cell: str, check_summary: str) -> str:
    """The "Website Status" cell: proposed or confirmed ("yes" also means confirmed). An older workbook has
    no such column: a website whose check said "Official" is read as confirmed, any other as proposed.
    No website, no status."""
    if not url:
        return ""
    word = (cell or "").strip().lower()
    if word in ("confirmed", "yes"):
        return "confirmed"
    if word in ("proposed", "no"):
        return "proposed"
    return "confirmed" if "(Official)" in (check_summary or "") else "proposed"


def read_sources_workbook(path: Path, cache_dir: Path):
    """Return (parastatals, citations, issues) as the research team left them."""
    issues: list[Issue] = []

    def team(severity, message, ref=None):
        issues.append(
            Issue(
                phase="initial_checks", severity=severity, message=message, ref=ref, audience="team"
            )
        )

    wb = load_workbook(path, data_only=True)
    units = unit_sheet(wb.sheetnames)
    for sheet in (units, CITATIONS_SHEET):
        if sheet not in wb.sheetnames:
            team(
                "error",
                f'The Sources workbook has no "{sheet}" sheet. Run Step 1 again to recreate it.',
            )
            return [], [], issues

    parastatals: list[Parastatal] = []
    for row_no, get, url in _rows(wb[units]):
        pid = re.sub(r"\s+", "", get("Parastatal ID")).upper()
        where = f"{units} sheet, row {row_no}"
        if not pid or not get("Parastatal Name"):
            team("error", f"{where}: every parastatal needs an ID and a name.")
            continue
        kind = canonical_type(get("Type")) if known_type(get("Type")) else None  # old names read
        if kind is None:
            team("error", f"{where}: the Type of {pid} must be one of: {', '.join(TYPES)}.", pid)
            continue
        if any(p.id == pid for p in parastatals):
            team("error", f"{where}: the ID {pid} is used twice.", pid)
            continue
        flags = {
            field: (_yes(get(label)) if get(label) else default)
            for label, (field, default) in FLAGS.items()
        }
        parastatals.append(
            Parastatal(
                id=pid,
                name=get("Parastatal Name"),
                type=kind,
                include=not get("Include?") or _yes(get("Include?")),
                found_by="Agent" if get("Found By") == "Agent" else "Your team",
                why_included=get("Why Included"),
                official_website=url("Official Website"),
                website_check=_check(url("Official Website"), get("Website Check")),
                website_status=_read_status(
                    url("Official Website"), get("Website Status"), get("Website Check")
                ),
                other_websites=[
                    c
                    for line in get("Other Websites Checked").splitlines()
                    if (c := _check(*line.rsplit(": ", 1)) if ": " in line else None)
                ],
                governing_act=get("Governing Act"),
                current_status=get("Current Status"),
                notes=get("Notes"),
                team_notes=get("Your Notes"),
                **flags,
            )
        )

    ids = {p.id for p in parastatals}
    citations: list[Source] = []
    for row_no, get, url in _rows(wb[CITATIONS_SHEET]):
        where = f"Citation Sheet, row {row_no}"
        link = url("Official URL")
        owner = get("Parastatal")
        owner = ALL_PARASTATALS if owner.lower() == ALL_PARASTATALS.lower() else owner.upper()
        if not link:
            flagged = (
                f' It is marked "{HUMAN_VERIFIED}" Yes, but a mark cannot stand without a link.'
                if _yes(get(HUMAN_VERIFIED))
                else ""
            )
            team(
                "warning",
                f"{where}: has no web link starting with http, so it was skipped.{flagged}",
            )
            continue
        if owner != ALL_PARASTATALS and owner not in ids:
            team(
                "warning",
                f'{where}: "{get("Parastatal")}" isn\'t on the {units} sheet. '
                f'Use an ID from that sheet or "{ALL_PARASTATALS}".',
            )
            continue
        team_row = get("Found By") != "Agent"
        text_path, copy_path = evidence_paths(cache_dir, link)
        score = get("Authority Score")
        citations.append(
            Source(
                citation_id=get("Citation ID"),
                parastatal_id=owner,
                title=get("Source Title") or link,
                url=link,
                source_type=get("Source Type"),
                useful_for=get("What This Source Is Useful For"),
                question_ids=[q.strip() for q in get("Question IDs").split(",") if q.strip()],
                use_for_answers=not get("Use for Answers?") or _yes(get("Use for Answers?")),
                verification_status=status
                if (status := get("Verification Status"))
                in {"Verified", "Not verified", "Human Verification Required"}
                else "Not verified",
                accessibility="Public"
                if get("Accessibility") == "Public"
                else "Not human-verified",
                current_status=get("Current/Active Status") or "Unknown",
                authority_score=float(score) if re.fullmatch(r"\d+(\.\d+)?", score) else 0,
                found_by="Your team" if team_row else "Agent",
                # Agent rows were tool-returned in an earlier run; they are re-tested, not trusted.
                provenance="research_team" if team_row else "phase1_citation_sheet",
                notes=get("Notes"),
                team_notes=get("Your Notes"),
                checked_at=get("Last Checked"),
                effective_date=get("Effective / As-of Date"),
                cutoff_check=get("Cut-off Check"),
                human_verified=_yes(get(HUMAN_VERIFIED)),
                copy_type=get(COPY_TYPE),
                copy_checked=_yes(get(COPY_CHECKED)),
                content_path=text_path,
                snapshot_path=copy_path,
            )
        )
    # Pages the team saved by hand (evidence/manual/<Citation ID>.pdf) for links that block
    # automated tools. Only rows that already have an ID can have one.
    citations, copy_issues = apply_saved_copies(citations, cache_dir)
    issues += copy_issues
    assign_citation_ids(citations)  # rows the team added get the next free ID
    return parastatals, citations, issues


SITE_PAGES_SHEET = "Site Pages"


def _write_site_pages(wb, workspace: Path) -> None:
    """The Site Pages sheet: every page the site crawl knows, one block per agency (crawl/run.py). The
    crawl state files in `<workspace>/crawl/` are the source; with none, the sheet is left out, so a
    workbook of a city that was never crawled looks as it always did."""
    from asics_agent.crawl import run as crawl_run
    from asics_agent.crawl.state import CrawlState

    rows = []
    dbs = sorted((workspace / "crawl").glob("*.db"))
    with_decisions = False
    for db_path in dbs:  # the three decision columns appear when any agency's crawl used the decision tool
        db = CrawlState(db_path)
        try:
            with_decisions = with_decisions or bool(db.decisions())
        finally:
            db.close()
    for db_path in dbs:
        db = CrawlState(db_path)
        try:
            rows += [(db_path.stem, *r) for r in crawl_run.site_page_rows(db, with_decisions=with_decisions)]
        finally:
            db.close()
    if not rows:
        return
    names = ["Parastatal", *crawl_run.SITE_PAGES_COLUMNS, *(crawl_run.DECISION_COLUMNS if with_decisions else ())]
    columns = [(n, []) for n in names]
    ws = _new_sheet(
        wb, SITE_PAGES_SHEET, columns, {"URL": 55, "Title": 40, "Page Type": 28, "Note": 50, "Promotion": 50, "Decision status": 40, "Questions kept": 30}
    )
    _write_rows(
        ws,
        columns,
        [((r[0], r[1]), dict(zip(names, r, strict=True))) for r in rows],
        ["Parastatal", "URL"],
    )


def team_row_count(sources: list[Source]) -> int:
    """How many Citation Sheet rows have Found By = Your team. A clean Step 1 run (ignore_team_links) must show 0."""
    return sum(s.found_by == "Your team" for s in sources)


def team_rows_text(sources: list[Source]) -> str:
    """The line the Step 1 result shows."""
    return f"Rows found by your team: {team_row_count(sources)} (a clean test run shows 0)."


def write_sources_workbook(
    path: Path,
    city_name: str,
    parastatals: list[Parastatal],
    sources: list[Source],
    questions: dict[str, Question],
    applicability: dict[str, list[str]],
    issues: list[Issue],
    unit_label: str = "Parastatal",
    run_info: list[tuple[str, str]] | None = None,
) -> Path:
    """Write the Sources workbook, backing up any previous version to history/.
    `run_info`: label/value rows for the last sheet, "Run Info" (see run_info.py)."""
    if path.exists():
        history = path.parent / "history"
        history.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, history / f"{path.stem}_{datetime.now():%Y%m%d-%H%M%S}.xlsx")
    assign_citation_ids(sources)
    out_dir = path.parent
    wb = Workbook()
    failures: list[tuple[str, str]] = []  # (sheet, why) for the sheets that could not be written (see _guarded)
    guide = wb.active
    guide.title = "How to Use"

    def write_guide():
        guide.column_dimensions["A"].width = 26
        guide.column_dimensions["B"].width = 100
        for a, b in GUIDE_ULG if unit_label == "ULG" else GUIDE:
            guide.append([a.format(city=city_name), b.format(city=city_name)])
        guide["A1"].font = Font(bold=True, size=14)
        for r in range(3, guide.max_row + 1):
            guide.cell(row=r, column=1).font = Font(bold=True)
            guide.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")

    _guarded(wb, "How to Use", write_guide, failures)

    ws = _new_sheet(
        wb,
        PARASTATALS_SHEET,
        PARASTATAL_COLUMNS,
        {
            "Parastatal Name": 40,
            "Why Included": 45,
            "Official Website": 35,
            "Website Check": 60,
            "Other Websites Checked": 45,
            "Website Status": 16,
            "Governing Act": 30,
            "Notes": 50,
            "Your Notes": 30,
        },
    )
    rows = []
    for p in parastatals:
        check = p.website_check
        rows.append(
            (
                (p.id,),
                {
                    "Parastatal ID": p.id,
                    "Parastatal Name": p.name,
                    "Type": TYPE_LABELS[p.type],
                    "Include?": "Yes" if p.include else "No",
                    "Found By": p.found_by,
                    "Why Included": p.why_included,
                    "Official Website": Link(p.official_website)
                    if p.official_website
                    else "Not confirmed",
                    "Website Check": check.summary if check else "",
                    "Other Websites Checked": "\n".join(
                        f"{c.url}: {c.score}/100 ({c.band})" for c in p.other_websites
                    ),
                    "Governing Act": p.governing_act,
                    "Current Status": p.current_status,
                    **{
                        label: "Yes" if getattr(p, field) else "No"
                        for label, (field, _) in FLAGS.items()
                    },
                    "Notes": p.notes,
                    "Your Notes": p.team_notes,
                    "Website Status": p.website_status,
                },
            )
        )
    mapping = _write_rows(ws, PARASTATAL_COLUMNS, rows, ["Parastatal ID"])
    for r, p in enumerate(parastatals, start=2):
        if p.website_check:
            colour = {"Official": "green", "Probably official": "amber"}.get(
                p.website_check.band, "red"
            )
            ws.cell(row=r, column=mapping["Website Check"]).fill = _FILLS[colour]
    _add_dropdown(ws, mapping["Include?"], ["Yes", "No"])
    _add_dropdown(ws, mapping["Website Status"], ["proposed", "confirmed"])
    _add_dropdown(ws, mapping["Type"], [*TYPES, ULG_TYPE_LABEL])  # the ULG row has its own type
    for label in FLAGS:
        _add_dropdown(ws, mapping[label], ["Yes", "No"])

    columns = CITATION_COLUMNS + (
        [(COPY_CHECKED, [])] if any(s.copy_checked for s in sources) else []
    )
    ws = _new_sheet(
        wb,
        CITATIONS_SHEET,
        columns,
        {
            "Source Title": 40,
            "Official URL": 45,
            "What This Source Is Useful For": 40,
            "Verification Status": 24,
            "Notes": 55,
            "Your Notes": 30,
            "Effective / As-of Date": 16,
            "Cut-off Check": 14,
            HUMAN_VERIFIED: 16,
            COPY_TYPE: 26,
            COPY_CHECKED: 14,
        },
    )
    ordered = sorted(sources, key=lambda s: (s.parastatal_id, s.citation_id))
    mapping = _write_rows(
        ws,
        columns,
        [
            (
                (s.citation_id,),
                {
                    "Citation ID": s.citation_id,
                    "Parastatal": s.parastatal_id,
                    "Source Title": s.title,
                    "Source Type": s.source_type,
                    "Official URL": Link(s.url),
                    "Saved Copy": _saved_copy(s.snapshot_path, out_dir),
                    "What This Source Is Useful For": s.useful_for,
                    "Question IDs": ", ".join(s.question_ids),
                    "Use for Answers?": "Yes" if s.use_for_answers else "No",
                    "Verification Status": s.verification_status,
                    "Accessibility": s.accessibility,
                    "Current/Active Status": s.current_status,
                    "Authority Score": s.authority_score,
                    "Found By": s.found_by,
                    "Notes": s.notes,
                    "Your Notes": s.team_notes,
                    "Last Checked": s.checked_at,
                    "Effective / As-of Date": s.effective_date,
                    "Cut-off Check": s.cutoff_check,
                    HUMAN_VERIFIED: "Yes" if s.human_verified else "",
                    COPY_TYPE: s.copy_type,
                    **({COPY_CHECKED: "Yes" if s.copy_checked else ""} if len(columns) > len(CITATION_COLUMNS) else {}),
                },
            )
            for s in ordered
        ],
        ["Citation ID"],
    )
    _add_dropdown(ws, mapping["Use for Answers?"], ["Yes", "No"])
    _add_dropdown(ws, mapping["Cut-off Check"], ["ok", "later", "unknown", "Bill-draft"])
    _add_dropdown(ws, mapping[HUMAN_VERIFIED], ["Yes", "No"])

    _guarded(wb, SITE_PAGES_SHEET, lambda: _write_site_pages(wb, out_dir), failures)
    _guarded(wb, COVERAGE_SHEET, lambda: _write_coverage(wb, parastatals, sources, questions, applicability), failures)

    for sheet, why in failures:
        issues = [*issues, Issue(phase="workbook", severity="warning", audience="team", message=(
            f"The {sheet} sheet could not be written ({why}). Everything else was saved; the sheet holds a note instead. "
            "Tell your developer: the run's saved work can build it again with no new cost (scripts/finalize_from_saved.py)."
        ))]  # fmt: skip
    _write_issue_sheets(wb, issues)
    _guarded(wb, "(units)", lambda: relabel_unit(wb, unit_label), failures, late=True)
    if run_info:
        _guarded(wb, run_info_mod.SHEET, lambda: run_info_mod.write_sheet(wb, run_info), failures, late=True)  # last sheet; the readers ignore it
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(path)
    except PermissionError:  # usually: the file is open in Excel on Windows
        path = path.with_name(f"{path.stem} (new {datetime.now():%H%M}).xlsx")
        wb.save(path)
    return path


def _guarded(wb, name: str, write, failures: list, late: bool = False) -> None:
    """Run one non-core sheet's writer. If it fails, the half-written sheet is replaced by a sheet that says "could not be
    written: <reason>", the failure is kept for a Needs Attention line, and the workbook still gets saved. (The Parastatals and
    Citation Sheets are the core: their failure stops the run, and the saved work can build them again.)"""
    import logging

    try:
        write()
    except Exception as exc:
        logging.exception("workbook sheet %s could not be written", name)
        why = f"{type(exc).__name__}: {exc}"[:300]
        failures.append((name, why))
        index = wb.sheetnames.index(name) if name in wb.sheetnames else len(wb.sheetnames)
        if name in wb.sheetnames:
            wb.remove(wb[name])
        if name != "(units)":
            ws = wb.create_sheet(name, index)
            ws["A1"], ws["B1"] = "could not be written", why
        if late and "Needs Attention" in wb.sheetnames:  # the issue sheets are already written: add the line there
            line = f"The {name} sheet could not be written ({why}). The saved work can build it again with no new cost."
            wb["Needs Attention"].append(["Warning", "", line])
            if "Technical Log" in wb.sheetnames:
                wb["Technical Log"].append(["warning", "workbook", "", "team", line])


def _write_coverage(wb, parastatals, sources, questions, applicability) -> None:
    ws = _new_sheet(
        wb, COVERAGE_SHEET, COVERAGE_COLUMNS, {"Question": 60, "Citations": 30, "Coverage": 40}
    )
    usable = [s for s in sources if s.use_for_answers and s.verification_status == "Verified"]
    rows = []
    for p in parastatals:
        if not p.include:
            continue
        for qid in applicability.get(p.id, []):
            q = questions[qid]
            if q.is_rollup:
                continue
            ids = [
                s.citation_id
                for s in usable
                if s.parastatal_id in (p.id, ALL_PARASTATALS) and q.id in s.question_ids
            ]
            rows.append(
                (
                    (p.id, q.raw_id),
                    {
                        "Parastatal": p.id,
                        "Question ID": q.raw_id,
                        "Question": q.text,
                        "Citations": ", ".join(ids),
                        "Coverage": "Has a source"
                        if ids
                        else "No source yet (add one if you know it)",
                    },
                )
            )
    mapping = _write_rows(ws, COVERAGE_COLUMNS, rows, ["Parastatal", "Question ID"])
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(row=r, column=mapping["Coverage"])
        cell.fill = _FILLS["green" if str(cell.value).startswith("Has") else "amber"]
    for cell in ws[1]:
        cell.fill = _HEADER_FILL
