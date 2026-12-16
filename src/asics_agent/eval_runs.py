"""The Eval page's runs: which runs exist for a city, what to call them, and the files each one holds.

READ ONLY and free (no model, no network). Three places hold runs:
  * the live outputs folder           <outputs>/cities/<city>/   (Step 1 workbook + answers/<run id>/)
  * clean test runs                   <outputs root>/_eval_runs/<city>_<date time>/.../cities/<city>/
  * a saved baseline (any folder)     <baseline>/Parastatal/cities/<city>/   (read as it is, never changed)

A run's plain name is: date, mode (Default, Strict, or "older run, mode not recorded"), normal or clean test run.
Mode comes from run_summary.json / sources_summary.json ("answer_mode"); clean or normal from "ignore_team_links"
in sources_summary.json. Nothing here reads either evaluation YAML file (eval_view.py does).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from asics_agent import run_info
from asics_agent import source_requirements as sr

BASELINE = Path.home() / "asics_clean_run_baseline_15dec"
MODE_NAMES = {
    "draft": "Default",
    "strict": "Strict",
    run_info.UNKNOWN: "older run, mode not recorded",
    run_info.MIXED: "mixed modes",
}
LIVE, CLEAN, BASELINE_KIND = "live", "clean", "baseline"
_STAMP = re.compile(r"(\d{8})-(\d{6})")


@dataclass(frozen=True)
class EvalRun:
    key: str
    label: str
    city: str
    kind: str  # live | clean | baseline
    city_dir: Path
    answers_book: Path | None  # the Step 2 workbook of this run (None: a Step 1 only run)
    mode: str  # draft | strict | unknown
    clean: bool | None  # True clean test run, False normal, None not recorded
    when: datetime | None

    @property
    def has_step2(self) -> bool:
        return self.answers_book is not None

    @property
    def mode_name(self) -> str:
        return MODE_NAMES.get(self.mode, MODE_NAMES[run_info.UNKNOWN])

    @property
    def sources_book(self) -> Path:
        return self.city_dir / f"ASICS_{self.city.replace(' ', '_')}_Sources.xlsx"

    @property
    def has_step1(self) -> bool:
        return self.sources_book.exists()


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stamp(text: str) -> datetime | None:
    m = _STAMP.search(text or "")
    if not m:
        return None
    try:
        return datetime.strptime("".join(m.groups()), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def clean_name(clean: bool | None) -> str:
    return (
        "clean test run"
        if clean
        else "normal run"
        if clean is False
        else "normal run (clean or normal not recorded)"
    )


def _label(kind: str, when: datetime | None, mode: str, clean: bool | None, has2: bool) -> str:
    stamp = f"{when:%d %b %Y %H:%M}" if when else "date not recorded"
    lead = "Saved baseline · " if kind == BASELINE_KIND else ""
    tail = "" if has2 else " · Step 1 only"
    return f"{lead}{stamp} · {MODE_NAMES.get(mode, MODE_NAMES[run_info.UNKNOWN])} · {clean_name(clean)}{tail}"


def _city_dirs(settings, city: str, baseline: Path | None) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    safe = re.sub(r"[^\w\- ]", "", city).strip()
    live = Path(settings.outputs_dir) / "cities" / safe
    if live.exists():
        out.append((LIVE, live))
    root = Path(getattr(settings, "outputs_root", None) or settings.outputs_dir) / "_eval_runs"
    if root.exists():
        for folder in sorted(root.glob(f"{safe.lower()}_*")) + sorted(root.glob(f"{safe}_*")):
            for rel in (("Parastatal", "cities", safe), ("cities", safe)):
                if (found := folder.joinpath(*rel)).exists():
                    out.append((CLEAN, found))
                    break
    if baseline is not None:
        for rel in (("Parastatal", "cities", safe), ("cities", safe)):
            if (found := Path(baseline).joinpath(*rel)).exists():
                out.append((BASELINE_KIND, found))
                break
    return out


def list_runs(settings, city: str, baseline: Path | None | str = "default") -> list[EvalRun]:
    """The runs of a city, newest first. A folder with Step 2 answers gives one run per answers run; a folder
    with none gives one Step 1 only run. Pass baseline=None to leave the saved baseline out."""
    runs: list[EvalRun] = []
    baseline = BASELINE if baseline == "default" else baseline
    for kind, folder in _city_dirs(settings, city, baseline):
        summary = _json(folder / "sources_summary.json")
        ignore = summary.get("ignore_team_links")
        clean = bool(ignore) if isinstance(ignore, bool) else (True if kind == CLEAN else None)
        run_id = str((summary.get("run") or {}).get("run_id") or "")
        step1_when = _stamp(run_id) or (
            datetime.fromtimestamp(folder.stat().st_mtime) if folder.exists() else None
        )
        books = []
        answers = folder / "answers"
        for d in sorted(answers.glob("*"), reverse=True) if answers.exists() else []:
            found = sorted(d.glob("*.xlsx"))
            if found:
                books.append((d, found[0]))
        if not books:
            mode = run_info.norm_mode(summary.get("answer_mode"))
            runs.append(
                EvalRun(
                    f"{kind}:{folder}",
                    _label(kind, step1_when, mode, clean, False),
                    city,
                    kind,
                    folder,
                    None,
                    mode,
                    clean,
                    step1_when,
                )
            )
        for d, book in books:
            mode = run_info.step2_mode(book) or run_info.UNKNOWN
            when = _stamp(d.name) or step1_when
            runs.append(
                EvalRun(
                    f"{kind}:{book}",
                    _label(kind, when, mode, clean, True),
                    city,
                    kind,
                    folder,
                    book,
                    mode,
                    clean,
                    when,
                )
            )
    return sorted(runs, key=lambda r: r.when or datetime.min, reverse=True)


# -- what a run holds -----------------------------------------------------------------------------------------------
@dataclass
class RunData:
    citations: list = field(default_factory=list)  # Citation Sheet rows (models.Source)
    parastatals: dict = field(default_factory=dict)  # agency id -> Parastatal
    step2: dict = field(default_factory=dict)  # (agency id, code key) -> {answer, score, class, ...}
    team_rows: int = 0


def _mtime(path: Path | None) -> int:
    try:
        return path.stat().st_mtime_ns if path is not None else 0
    except OSError:
        return 0


def load_run(run: EvalRun) -> RunData:
    return _load(str(run.sources_book), _mtime(run.sources_book), str(run.answers_book or ""), _mtime(run.answers_book), run.city)


@lru_cache(maxsize=12)
def _load(sources: str, _m1: int, answers: str, _m2: int, city: str) -> RunData:
    from asics_agent.sources_workbook import read_sources_workbook, team_row_count

    data = RunData()
    book = Path(sources)
    unit_ids: dict[str, str] = {}
    if book.exists():
        parastatals, citations, _ = read_sources_workbook(book, book.parent / "evidence")
        data.citations = list(citations)
        data.parastatals = {p.id: p for p in parastatals}
        data.team_rows = team_row_count(data.citations)
        for p in parastatals:
            unit_ids[p.id.casefold()] = p.id
            unit_ids[p.name.casefold()] = p.id
    if answers:
        data.step2 = read_step2(Path(answers), unit_ids)
    return data


def read_step2(book: Path, unit_ids: dict) -> dict:
    """{(agency id, code key): {...}} from a Step 2 answers workbook: the answer text, proposed score, class,
    confidence, notes and citation id of every row. Read only."""
    from openpyxl import load_workbook

    from asics_agent.workbook import canonical_header, is_scoring_sheet

    try:
        wb = load_workbook(book, read_only=True, data_only=True)
    except OSError:
        return {}
    sheet = next((w for w in wb.worksheets if is_scoring_sheet(w.title)), None)
    if sheet is None:
        return {}
    rows = sheet.iter_rows(values_only=True)
    header = [canonical_header(str(h or "")) for h in next(rows, ())]
    col = {h: i for i, h in enumerate(header)}
    if "Parastatal" not in col or "Question ID" not in col:
        return {}

    def get(r, name):
        return r[col[name]] if name in col and col[name] < len(r) else None

    out = {}
    for r in rows:
        unit = unit_ids.get(str(get(r, "Parastatal") or "").casefold())
        if not unit:
            continue
        out[(unit, sr.code_key(str(get(r, "Question ID") or "")))] = {
            "answer": str(get(r, "Answer") or ""),
            "score": get(r, "Proposed Score"),
            "class": str(get(r, "Class") or ""),
            "status": str(get(r, "Status") or ""),
            "confidence": str(get(r, "Confidence") or ""),
            "checked": str(get(r, "What I Checked") or ""),
            "notes": str(get(r, "Notes") or ""),
            "cid": str(get(r, "Citation ID") or ""),
        }
    return out


# -- the people's answers (the merged human scoring files) ----------------------------------------------------------
HUMAN_TEXT = (
    "Response Summary",
    "Scorer Comments (Why the score was given)",
    "Additional Comments",
)
HUMAN_REFS = ("Chapter", "Provision", "Clause", "Page Number")


def _filled(v) -> bool:
    s = "" if v is None else str(v).strip()
    return bool(s) and not s.startswith(("=", "[Migrated"))


@lru_cache(maxsize=4)
def _human(paths: tuple, _mtimes: tuple) -> dict:
    from openpyxl import load_workbook

    out: dict = {}
    for p in paths:
        try:
            wb = load_workbook(p, read_only=True, data_only=True)
        except OSError:
            continue
        for ws in wb.worksheets:
            if not re.match(r"^[A-Z]{2,4}[ -]?\d", ws.title):  # a question's sheet ("DPG 1a"), not a summary
                continue
            rows = list(ws.iter_rows(values_only=True))
            head = next((i for i, r in enumerate(rows) if r and r[0] == "City"), None)
            if head is None:
                continue
            hdr = [str(h or "") for h in rows[head]]
            idx = {h: i for i, h in enumerate(hdr)}
            if "Parastatal Name" not in idx:
                continue
            for r in rows[head + 1 :]:
                if not r or not _filled(r[0]) or not _filled(r[idx["Parastatal Name"]]):
                    continue
                parts = [
                    str(r[idx[h]]).strip()
                    for h in HUMAN_TEXT
                    if h in idx and _filled(r[idx[h]])
                ]
                refs = [
                    f"{h}: {str(r[idx[h]]).strip()}"
                    for h in HUMAN_REFS
                    if h in idx and _filled(r[idx[h]])
                ]
                text = " ".join(parts)
                out[(str(r[0]).casefold(), str(r[idx["Parastatal Name"]]).casefold(), sr.code_key(ws.title))] = {
                    "text": text,
                    "refs": "; ".join(refs),
                }
    return out


def human_answers(paths: list[Path]) -> dict:
    """{(city, agency, code key): {"text", "refs"}} from the merged human files: the scorer's comment (why the
    score was given) plus the Response Summary and Additional Comments where filled. The structured columns
    of the Response Summary were almost never filled, so the comment is the people's answer."""
    ps = tuple(sorted(str(p) for p in paths))
    return _human(ps, tuple(_mtime(Path(p)) for p in ps))
