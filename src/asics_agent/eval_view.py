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

from asics_agent import draft_eval, run_info
from asics_agent import draft_mode as dm
from asics_agent.config import PROJECT_ROOT

STRICT, DRAFT = dm.STRICT, dm.DRAFT

# the stages a cited link passes on its way to an answer (the order of docs/CITATION_GAP_REPORT.md: a to d)
STAGES = ("In the sheet", "Usable", "Tagged for the question", "Read by Step 2", "Used by Step 2")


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
            out.append(
                {
                    "id": d.name,
                    "dir": d,
                    "workbook": books[0],
                    "mode": run_mode(d),  # the bucket: a run with no key is listed as strict
                    "file_mode": run_info.step2_mode(
                        books[0]
                    ),  # what the file says: draft, strict or unknown
                }
            )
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
    saved_step2 = {city: c["step2"] for city, c in data["cities"].items()}
    for city, c in data["cities"].items():
        run = draft_runs.get(city)
        if run is not None:
            c["step2"] = er.step2_table(
                data["settings"],
                city.lower(),
                c["unit_ids"],
                data["raw_to_code"],
                answers=run["workbook"],
            )
    out["row_view"] = rows_view(rows, data)
    out["citation_view"] = citation_view(rows, data)
    out["citation_coverage"] = citation_coverage(rows, data)
    out["step1_report"] = step1_report(rows, data)
    for city, c in data["cities"].items():
        c["step2"] = saved_step2[city]
    if write_to is not None:
        data["rows"] = rows
        from asics_agent import bank_version as bv

        data["bank_name"] = bv.bank_version(data["settings"].question_bank, data["bank"]).version
        er.write_results(Path(write_to), rows, data, er.usage_runs(data["settings"]), "")
        out["excel"] = Path(write_to)
    return out


# -- the row view, the citation view and the headline number ----------------------------------------------------
_REVIEWED = re.compile(r"Citations reviewed:\s*([^.]*)")


def _usable(c) -> bool:
    return c.verification_status == "Verified" and bool(c.use_for_answers)


def _matches(citations, unit: str, url: str):
    from asics_agent.models import ALL_PARASTATALS
    from asics_agent.scoring.compare import normalise_url

    want = normalise_url(url)
    return [
        c
        for c in citations
        if c.parastatal_id in (unit, ALL_PARASTATALS) and normalise_url(c.url) == want
    ]


def _read_ids(notes: str) -> set[str]:
    from asics_agent.agents.final_qa import CITATION_ID

    ids = set()
    for m in _REVIEWED.finditer(notes or ""):
        ids |= {f"{p}-{n}" for p, n in CITATION_ID.findall(m.group(1))}
    return ids


def _used_ids(cid: str, notes: str) -> set[str]:
    from asics_agent.agents.final_qa import citations_used
    from asics_agent.models import Answer

    # the ids after "Citations reviewed:" are the ones READ, not the ones used
    notes = (notes or "").split("Citations reviewed:")[0]
    return set(
        citations_used(Answer(parastatal_id="x", question_id="x", citation_id=cid, notes=notes))
    )


def classify_link(matches, code: str, step2: dict) -> dict:
    """How far one cited link got: {"stage", "reason", "id", flags...}. `matches` are the Citation Sheet rows with
    the link's address (the agency's, or "All parastatals"); `step2` is the Step 2 row of the question
    ({"notes", "cid"}). The best row wins when several match. Reads nothing else: no model, no network."""
    from asics_agent import source_requirements as sr

    if not matches:
        return {
            "in_sheet": False,
            "usable": False,
            "tagged": False,
            "read": False,
            "used": False,
            "id": "",
            "stage": "Not in the sheet",
            "reason": "Not in the Citation Sheet",
        }
    read, used = (
        _read_ids(step2.get("notes", "")),
        _used_ids(step2.get("cid", ""), step2.get("notes", "")),
    )
    want = sr.code_key(code)

    def depth(c):
        usable = _usable(c)
        tagged = usable and want in {sr.code_key(q) for q in c.question_ids}
        return (usable, tagged, tagged and c.citation_id in read, tagged and c.citation_id in used)

    best = max(matches, key=depth)
    usable, tagged, was_read, was_used = depth(best)
    if not usable:
        why = (
            "In the sheet but not Verified"
            if best.verification_status != "Verified"
            else "In the sheet but Use for Answers = No"
        )
        stage = "In the sheet"
    elif not tagged:
        why, stage = "Usable, but not tagged for this question", "Usable"
    elif not was_read:
        why, stage = (
            "Tagged for the question, but Step 2 did not read it",
            "Tagged for the question",
        )
    elif not was_used:
        why, stage = "Read by Step 2, but not used in the answer", "Read by Step 2"
    else:
        why, stage = "Used by the Step 2 answer", "Used by Step 2"
    return {
        "in_sheet": True,
        "usable": usable,
        "tagged": tagged,
        "read": was_read,
        "used": was_used,
        "id": best.citation_id,
        "stage": stage,
        "reason": why,
        "human_verified": bool(best.human_verified),
        "found_by": best.found_by,
    }


def citation_view(rows: list[dict], data: dict) -> list[dict]:
    """One row per link people cited for an eval row (data/eval_set.yaml human_sources)."""
    out = []
    for r in rows:
        c = data["cities"][r["city"]]
        step2 = c["step2"].get((r["parastatal"], r["question"]), {})
        for url in r["human_sources"]:
            k = classify_link(_matches(c["citations"], r["parastatal"], url), r["question"], step2)
            out.append(
                {
                    "City": r["city"],
                    "Agency": r["parastatal"],
                    "Question": r["question"],
                    "Link": url,
                    "In the sheet": "Yes" if k["in_sheet"] else "No",
                    "Citation ID": k["id"],
                    "Usable": "Yes" if k["usable"] else "No",
                    "Tagged for the question": "Yes" if k["tagged"] else "No",
                    "Read by Step 2": "Yes" if k["read"] else "No",
                    "Used by Step 2": "Yes" if k["used"] else "No",
                    "Reason": k["reason"],
                }
            )
    return out


def team_links(rows: list[dict]) -> dict:
    """The distinct links people cited, with the key the headline counts them by: {(city, agency, normalised address):
    {"url": the address as first written, "questions": [question codes that cite it]}}. `citation_coverage` counts
    the same keys, so the number here is the Eval page's "links" number (Bengaluru: 64)."""
    from asics_agent.scoring.compare import normalise_url

    out: dict = {}
    for r in rows:
        for url in r["human_sources"]:
            slot = out.setdefault((r["city"], r["parastatal"], normalise_url(url)), {"url": url, "questions": []})
            if r["question"] not in slot["questions"]:
                slot["questions"].append(r["question"])
    return out


def citation_coverage(rows: list[dict], data: dict) -> dict:
    """The headline: of the distinct links people cited (city, agency, address), how many are in the sheet and
    usable (Verified and marked for use): found by the app alone, with the team's links added, and not captured."""
    from asics_agent.scoring.compare import normalise_url

    seen, tally = set(), {"links": 0, "in_sheet": 0, "usable": 0, "app_alone": 0, "not_captured": 0}
    for r in rows:
        cits = data["cities"][r["city"]]["citations"]
        for url in r["human_sources"]:
            key = (r["city"], r["parastatal"], normalise_url(url))
            if key in seen:
                continue
            seen.add(key)
            m = _matches(cits, r["parastatal"], url)
            ok = [c for c in m if _usable(c)]
            tally["links"] += 1
            tally["in_sheet"] += bool(m)
            if ok:
                tally["usable"] += 1
                tally["app_alone"] += not any(c.human_verified for c in ok)
            else:
                tally["not_captured"] += 1
    tally["with_team"] = tally["usable"]
    return tally


def rows_view(rows: list[dict], data: dict) -> list[dict]:
    """One row per human-scored question: the person's score, Step 2 and Step 3 scores, Match, Points off and the
    confidence. Match and Points off compare the person with Step 3 (else Step 2); blank when the AI left it blank."""
    from asics_agent.scoring.tolerance import close

    out = []
    for r in rows:
        c = data["cities"][r["city"]]
        key = (r["parastatal"], r["question"])
        s2 = c["step2"].get(key, {})
        cmp_row = c["rows"].get(key)
        s3 = cmp_row.ai_score if cmp_row is not None and cmp_row.ai_score_from == "Step 3" else None
        s2score = s2.get("score")
        ai = s3 if s3 is not None else s2score
        person = r["human_score"]
        level = (
            cmp_row.ai_level if cmp_row is not None and s3 is not None and cmp_row.ai_level else ""
        ) or (draft_eval.level_of(s2.get("confidence")) if s2.get("checked") else "")
        out.append(
            {
                "City": r["city"],
                "Agency": r["parastatal"],
                "Question": r["question"],
                "Section": r["section"],
                "Person's score": person,
                "Step 2 score": s2score,
                "Step 3 score": s3,
                "Match": "" if ai is None else ("Yes" if close(ai, person) else "No"),
                "Points off": None if ai is None else round(float(ai) - float(person), 4),
                "Confidence": level or "",
            }
        )
    return out


# -- Step 1 report by city: DEV (Bengaluru) and TEST (Bhubaneswar) ------------------------------------------------
# EVALUATION ONLY: data/eval_expected_sites.yaml is read here and nowhere else. Step 1 never reads it.
EXPECTED_SITES = PROJECT_ROOT / "data" / "eval_expected_sites.yaml"
DOCUMENT_SUFFIXES = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx")
GROUPS = (
    ("DEV (Bengaluru, all rows)", lambda r: r["city"] == "Bengaluru"),
    (
        "TEST (Bhubaneswar, test rows)",
        lambda r: r["city"] == "Bhubaneswar" and r["split"] == "test",
    ),
)


def expected_sites(path: Path | None = None) -> dict[tuple[str, str], str]:
    """{(city, agency): domain}. Evaluation only."""
    import yaml

    file = path or EXPECTED_SITES
    if not file.exists():
        return {}
    raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    return {
        (str(city), str(agency)): str(domain).strip().lower().removeprefix("www.")
        for city, agencies in raw.items()
        for agency, domain in (agencies or {}).items()
    }


def host_of(url: str) -> str:
    from asics_agent.scoring.compare import normalise_url

    return normalise_url(url).split("/", 1)[0].split("?", 1)[0]


def _file_name(url: str) -> str:
    from urllib.parse import unquote, urlsplit

    name = unquote(urlsplit(url or "").path.rsplit("/", 1)[-1]).lower()
    return name if name.endswith(DOCUMENT_SUFFIXES) else ""


def soft_match(citations, unit: str, url: str) -> str:
    """ "" when no usable row is a soft match of the cited link, else "same document" or "same site and page type".
    Soft = not the same address. Same document: the same file name at a different address. Same site and page
    type: the same host and one of the page types the link's address shows (crawl/pages.py). Only usable rows
    (Verified, Use for Answers = Yes) of the agency or "All parastatals" count."""
    from asics_agent.crawl import pages
    from asics_agent.models import ALL_PARASTATALS

    mine = [c for c in citations if c.parastatal_id in (unit, ALL_PARASTATALS) and _usable(c)]
    name, host = _file_name(url), host_of(url)
    if name and any(_file_name(c.url) == name for c in mine):
        return "same document"
    wanted = set(pages.classify(url=url).types)
    if host and wanted:
        for c in mine:
            if host_of(c.url) == host and wanted & set(
                pages.classify(url=c.url, title=c.title).types
            ):
                return "same site and page type"
    return ""


def step1_report(rows: list[dict], data: dict, sites: dict | None = None) -> list[dict]:
    """One entry per group (DEV, TEST): link capture (exact, soft, not found), home page per agency (evaluation
    only) and the stage drop-off of every cited link. Reads files only. The overall `acquisition` number is not
    touched."""
    from asics_agent.scoring.compare import normalise_url

    sites = expected_sites() if sites is None else sites
    out = []
    for name, pick in GROUPS:
        group = [
            r for r in rows if pick(r) and r["city"] in data["cities"]
        ]  # a city without a workbook is skipped
        seen, capture = set(), {"links": 0, "exact": 0, "soft": 0, "not_found": 0}
        stages = {s: 0 for s in STAGES}
        stages["Cited (link uses)"] = 0
        for r in group:
            c = data["cities"][r["city"]]
            step2 = c["step2"].get((r["parastatal"], r["question"]), {})
            for url in r["human_sources"]:
                m = _matches(c["citations"], r["parastatal"], url)
                k = classify_link(m, r["question"], step2)
                stages["Cited (link uses)"] += 1
                for stage, flag in zip(
                    STAGES, ("in_sheet", "usable", "tagged", "read", "used"), strict=True
                ):
                    stages[stage] += bool(k[flag])
                key = (r["city"], r["parastatal"], normalise_url(url))
                if key in seen:
                    continue
                seen.add(key)
                capture["links"] += 1
                if any(_usable(x) for x in m):
                    capture["exact"] += 1
                elif soft_match(c["citations"], r["parastatal"], url):
                    capture["soft"] += 1
                else:
                    capture["not_found"] += 1
        homes = []
        for city, agency in sorted({(r["city"], r["parastatal"]) for r in group}):
            p = data["cities"][city]["parastatals"].get(agency)
            site = (getattr(p, "official_website", "") or "") if p else ""
            want = sites.get((city, agency), "")
            got = host_of(site)
            status = (
                "No expected domain (evaluation list)"
                if not want
                else "No website in the sheet"
                if not got
                else "Right"
                if got == want
                else "Wrong"
            )
            homes.append(
                {
                    "City": city,
                    "Agency": agency,
                    "Expected domain": want,
                    "In the sheet": got,
                    "Home page": status,
                }
            )
        out.append(
            {
                "group": name,
                "rows": len(group),
                "capture": capture,
                "stages": stages,
                "homes": homes,
                "home_right": f"{sum(h['Home page'] == 'Right' for h in homes)} of {len(homes)}",
            }
        )
    return out


def step1_only(settings, rows: list[dict] | None = None) -> list[dict]:
    """The Step 1 report from the Sources workbooks alone (no Step 2 answers, no scores needed), so it works on a
    clean run in a scratch folder (ASICS_OUTPUTS_DIR). A city with no Sources workbook there is left out. Without
    Step 2 answers the stages "Read by Step 2" and "Used by Step 2" are 0."""
    import yaml

    from asics_agent.sources_workbook import read_sources_workbook, sources_path, workspace_for

    rows = (
        rows
        or yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text(encoding="utf-8"))[
            "rows"
        ]
    )
    data: dict = {"cities": {}}
    for city in sorted({r["city"] for r in rows}):
        workspace = workspace_for(settings.outputs_dir, city.lower())
        path = sources_path(workspace, city.lower())
        if not path.exists():
            continue
        parastatals, citations, _ = read_sources_workbook(path, workspace / "evidence")
        data["cities"][city] = {
            "citations": citations,
            "parastatals": {p.id: p for p in parastatals},
            "step2": {},
        }
    return step1_report(rows, data)


# =====================================================================================================================
# The rebuilt Eval page: ONE city, ONE run (eval_runs.py), three sections. Free: reads files, no model, no network.
# EVALUATION ONLY: this module reads data/eval_set.yaml and data/eval_expected_sites.yaml. Step 1 and the link hook
# never import it (tests/test_eval_sections.py checks).
# =====================================================================================================================
SAME, DOC, SITE, NOT_FOUND = (
    "Same address",
    "Same document or close match",
    "Same site, different page",
    "Not found",
)
LINK_TYPES = (SAME, DOC, SITE, NOT_FOUND)
COVERED = (SAME, DOC)  # what the headline "% of human citations covered" counts
# A separate state, never part of the exact headline: the same page with its slug written differently.
SLUG = "Same address (slug tolerant)"

_NUMBERED = re.compile(r"^/\d+/")
_FILE_NAME = re.compile(r"\.[A-Za-z0-9]{2,5}$")


def tolerant_key(url: str) -> str:
    """EVALUATION ONLY. A looser key than `normalise_url`, for the same page written differently:
    * every address: %20 and a literal space are the same;
    * a numbered page (the path starts /<page number>/, like these sites' CMS): the slug is lowercased, spaces and
      underscores become hyphens, a trailing "/en" is dropped. Page number, slug and query are compared;
    * a file (the last segment ends in an extension): nothing more than the %20 / space rule (files are case sensitive).
    Not folded: /kn (Kannada) stays different from English; the query string always counts (two pages that differ only
    by ?section=... stay two). Known risk: a bare address and its /en twin look the same, and on these sites the bare
    address is often the Kannada page."""
    from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

    text = str(url or "").strip()
    if not text:
        return ""
    parts = urlsplit(text if "//" in text else "//" + text)
    host = parts.netloc.lower().removeprefix("www.")
    path = unquote(parts.path).rstrip("/")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")))
    if _NUMBERED.match(path) and not _FILE_NAME.search(path.rsplit("/", 1)[-1]):
        path = re.sub(r"/en$", "", re.sub(r"[\s_]+", "-", path.lower()))
    return f"{host}{path}" + (f"?{query}" if query else "")


def slug_hit(citations, unit: str, url: str) -> str:
    """The id of a usable Citation Sheet row of the agency (or "All parastatals") that is the same page by the
    tolerant key, else "". Only asked when the exact test did not cover the link."""
    from asics_agent.models import ALL_PARASTATALS

    want = tolerant_key(url)
    for c in citations:
        if c.parastatal_id in (unit, ALL_PARASTATALS) and _usable(c) and tolerant_key(c.url) == want:
            return c.citation_id
    return ""


def eval_rows(city: str | None = None) -> list[dict]:
    """The eval set rows (data/eval_set.yaml), of one city when `city` is given."""
    import yaml

    rows = yaml.safe_load((PROJECT_ROOT / "data" / "eval_set.yaml").read_text(encoding="utf-8"))["rows"]
    return [r for r in rows if city is None or r["city"] == city]


def is_team(c) -> bool:
    """A Citation Sheet row the team supplied (Found By = Your team) or a person verified. The rest are the app's own."""
    return bool(c.human_verified) or c.found_by == "Your team"


def _kind(cits, unit: str, url: str) -> tuple[str, str]:
    """(link type, citation id) of one cited link against the usable rows `cits`."""
    hit = [c for c in _matches(cits, unit, url) if _usable(c)]
    if hit:
        return SAME, hit[0].citation_id
    soft = soft_match(cits, unit, url)
    if soft == "same document":
        return DOC, ""
    if soft:
        return SITE, ""
    return NOT_FOUND, ""


def _pct(n: int, of: int) -> str:
    return f"{100 * n / of:.0f}%" if of else "-"


def citations_section(rows: list[dict], rd) -> dict:
    """Section 1. {"headline", "table", "by_agency", "extras"}. Every link is judged twice: against ALL usable
    Citation Sheet rows ("with the team's links") and against the app's own rows only ("by the AI alone"). On a
    clean test run there are no team rows, so the two are equal."""
    from asics_agent.scoring.compare import normalise_url

    cits = rd.citations
    own = [c for c in cits if not is_team(c)]
    table, distinct = [], {}
    for r in rows:
        for url in r["human_sources"]:
            with_team, cid = _kind(cits, r["parastatal"], url)
            alone, _ = _kind(own, r["parastatal"], url)
            slug_team = slug_hit(cits, r["parastatal"], url) if with_team not in COVERED else ""
            slug_alone = slug_hit(own, r["parastatal"], url) if alone not in COVERED else ""
            table.append(
                {
                    "Agency": r["parastatal"],
                    "Question": r["question"],
                    "Section": r["section"],
                    "Split (eval set)": r["split"],
                    "Human link": url,
                    "With the team's links": with_team,
                    "By the AI alone": alone,
                    "Citation ID": cid,
                    "Slug tolerant": SLUG if slug_team else "",
                    "Slug tolerant, by the AI alone": SLUG if slug_alone else "",
                    "Citation ID (slug tolerant)": slug_team,
                }
            )
            distinct.setdefault(
                (r["parastatal"], normalise_url(url)), (with_team, alone, bool(slug_team), bool(slug_alone))
            )
    n = len(distinct)

    def count(side: int) -> dict:
        out = {t: 0 for t in LINK_TYPES}
        for v in distinct.values():
            out[v[side]] += 1
        return out

    team_c, ai_c = count(0), count(1)
    head = {
        "links": n,
        "with_team": sum(team_c[t] for t in COVERED),
        "ai_alone": sum(ai_c[t] for t in COVERED),
        "counts_with_team": team_c,
        "counts_ai": ai_c,
        "team_rows": sum(is_team(c) for c in cits),
        "in_sheet_rows": len(cits),
    }
    head["slug_with_team"] = sum(v[2] for v in distinct.values())
    head["slug_ai_alone"] = sum(v[3] for v in distinct.values())
    head["with_team_incl_slug"] = head["with_team"] + head["slug_with_team"]
    head["ai_alone_incl_slug"] = head["ai_alone"] + head["slug_ai_alone"]
    by_agency = []
    for agency in sorted({a for a, _ in distinct}):
        mine = [v for (a, _), v in distinct.items() if a == agency]
        by_agency.append(
            {
                "Agency": agency,
                "Human links": len(mine),
                "Covered, with the team's links": sum(v[0] in COVERED for v in mine),
                "Covered, by the AI alone": sum(v[1] in COVERED for v in mine),
                "Not found (AI alone)": sum(v[1] == NOT_FOUND for v in mine),
                "Covered incl. slug tolerant": sum(v[0] in COVERED or v[2] for v in mine),
                "Covered by the AI alone incl. slug tolerant": sum(v[1] in COVERED or v[3] for v in mine),
            }
        )
    cited = {(a, k) for a, k in distinct}
    extras = []
    for c in own:
        if _usable(c) and c.parastatal_id in {r["parastatal"] for r in rows}:
            if (c.parastatal_id, normalise_url(c.url)) not in cited:
                extras.append(
                    {
                        "Agency": c.parastatal_id,
                        "Citation ID": c.citation_id,
                        "Title": c.title,
                        "Link": c.url,
                        "Source type": c.source_type,
                        "Found by": c.found_by,
                    }
                )
    return {"headline": head, "table": table, "by_agency": by_agency, "extras": extras}


def step1_advanced(rows: list[dict], rd, city: str, sites: dict | None = None) -> list[dict]:
    """The earlier Step 1 report for this city (exact, soft match, not found, stages, home page), unchanged, so
    the old soft-match total can be reconciled. It keeps its own group labels (see the DEV and TEST note)."""
    from asics_agent import source_requirements as sr

    step2 = {
        (r["parastatal"], r["question"]): rd.step2.get((r["parastatal"], sr.code_key(r["question"])), {})
        for r in rows
    }
    data = {"cities": {city: {"citations": rd.citations, "parastatals": rd.parastatals, "step2": step2}}}
    return [g for g in step1_report(rows, data, sites) if g["rows"]]


def band_levels(bank) -> dict:
    """{code key: the question's own score levels, low to high} where its methodology lists them."""
    from asics_agent import source_requirements as sr
    from asics_agent.scoring.score_levels import score_levels

    out = {}
    for q in bank.values():
        try:
            rule = score_levels(q.methodology, q.max_score or 0, code=q.id)
        except Exception:  # a question whose methodology cannot be read has no band
            continue
        if rule.kind in ("levels", "mismatch") and len(rule.levels) >= 2:
            out[sr.code_key(q.id)] = tuple(sorted(rule.levels))
    return out


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _band(levels, a: float, b: float) -> int | None:
    """Steps between the levels nearest to a and b (None when the question lists no levels)."""
    if not levels:
        return None
    near = lambda x: min(range(len(levels)), key=lambda i: abs(levels[i] - x))  # noqa: E731
    return abs(near(a) - near(b))


def step3_scores(settings) -> dict:
    """{(city, agency, code): score} from the CURRENT AI scoring files (Step 3 is not saved per run). {} if none."""
    from asics_agent.scoring import compare_run as cr
    from asics_agent.scoring.template_import import normalise_code

    try:
        paths = cr.ai_files(settings) if settings.scoring_templates else []
        reads = cr.read_human(list(paths), "AI") if paths else []
    except Exception:
        return {}
    return {
        (r.city.casefold(), r.parastatal.casefold(), normalise_code(r.code) or r.code): r.score
        for read in reads
        for r in read.rows
    }


def scores_section(rows: list[dict], rd, levels: dict, step3: dict | None = None) -> dict:
    """Section 3. The run's own Step 2 proposed score against the person's score. `step3` (the current AI scoring
    files) adds a second pair of numbers for the live run only."""
    from asics_agent import source_requirements as sr
    from asics_agent.scoring.tolerance import close

    table = []
    for r in rows:
        key = sr.code_key(r["question"])
        ai = _num(rd.step2.get((r["parastatal"], key), {}).get("score"))
        human = float(r["human_score"])
        s3 = None
        if step3:
            s3 = _num(step3.get((r["city"].casefold(), r["parastatal"].casefold(), r["question"])))
        band = None if ai is None else _band(levels.get(key), ai, human)
        s3band = None if s3 is None else _band(levels.get(key), s3, human)
        table.append(
            {
                "Agency": r["parastatal"],
                "Question": r["question"],
                "Section": r["section"],
                "Split (eval set)": r["split"],
                "Human score": human,
                "AI score (Step 2)": ai,
                "Difference (AI - human)": None if ai is None else round(ai - human, 2),
                "Result": "AI left it blank"
                if ai is None
                else "Exact"
                if close(ai, human)
                else "Within one band"
                if band is not None and band <= 1
                else "Further off",
                "Step 3 score (current files)": s3,
                "Step 3 result": ""
                if s3 is None
                else "Exact"
                if close(s3, human)
                else "Within one band"
                if s3band is not None and s3band <= 1
                else "Further off",
                "Confidence": rd.step2.get((r["parastatal"], key), {}).get("confidence", ""),
            }
        )

    def head(col: str) -> dict:
        scored = [t for t in table if t[col] not in ("", "AI left it blank")]
        exact = sum(t[col] == "Exact" for t in scored)
        near = sum(t[col] in ("Exact", "Within one band") for t in scored)
        return {
            "questions": len(table),
            "scored": len(scored),
            "blank": len(table) - len(scored),
            "exact": exact,
            "within_one": near,
            "exact_pct": _pct(exact, len(scored)),
            "within_one_pct": _pct(near, len(scored)),
        }

    out = {"headline": head("Result"), "table": table}
    out["step3"] = head("Step 3 result") if step3 and any(t["Step 3 result"] for t in table) else None
    return out


def answers_section(rows: list[dict], rd, humans: dict, min_share: float = 0.5) -> dict:
    """Section 2. AI answer against the person's answer, with a free, rough fact comparison (eval_answers.py).
    A section (DPG, SC, UPD) where fewer than `min_share` of the rows have a human answer on file is not compared:
    its rows say "no human answer on file"."""
    from asics_agent import eval_answers as ea
    from asics_agent import source_requirements as sr

    have = {}
    for r in rows:
        h = humans.get((r["city"].casefold(), r["parastatal"].casefold(), sr.code_key(r["question"])), {})
        have[(r["parastatal"], r["question"])] = h
    share: dict[str, list[int]] = {}
    for r in rows:
        s = share.setdefault(r["section"], [0, 0])
        s[1] += 1
        s[0] += bool(have[(r["parastatal"], r["question"])].get("text"))
    thin = sorted(sec for sec, (n, tot) in share.items() if tot and n / tot < min_share)
    table, flags = [], []
    for r in rows:
        h = have[(r["parastatal"], r["question"])]
        a = rd.step2.get((r["parastatal"], sr.code_key(r["question"])), {})
        human_text = "" if r["section"] in thin else h.get("text", "")
        flag, why = ea.compare(human_text, a.get("answer", ""))
        if r["section"] in thin:
            why = "no human answer on file (too few for this section)"
        flags.append(flag)
        table.append(
            {
                "Agency": r["parastatal"],
                "Question": r["question"],
                "Section": r["section"],
                "Split (eval set)": r["split"],
                "Human answer": human_text,
                "Human provision": h.get("refs", "") if human_text else "",
                "AI answer": a.get("answer", ""),
                "AI class": a.get("class", ""),
                "Human score": float(r["human_score"]),
                "AI score (Step 2)": _num(a.get("score")),
                "Rough match": flag,
                "Why": why,
            }
        )
    counts = ea.tally(flags)
    on_file = {sec: f"{n} of {tot}" for sec, (n, tot) in sorted(share.items())}
    return {
        "headline": {
            "rough_match": counts[ea.MATCH],
            "comparable": counts["comparable"],
            "rough_match_pct": _pct(counts[ea.MATCH], counts["comparable"]),
            "partly": counts[ea.PARTLY],
            "differs": counts[ea.DIFFERS],
            "cant_compare": counts[ea.CANT],
            "questions": len(rows),
        },
        "table": table,
        "human_on_file": on_file,
        "no_human_answer_sections": thin,
    }


def side_by_side(a: list[dict], b: list[dict], keys: tuple, values: tuple) -> list[dict]:
    """Two runs of the same table side by side: the key columns, then each value column for run A and run B,
    and "Changed" (Yes when any value differs). Rows only in one run show blanks for the other."""
    index = lambda rows: {tuple(r[k] for k in keys): r for r in rows}  # noqa: E731
    ia, ib = index(a), index(b)
    out = []
    for key in list(ia) + [k for k in ib if k not in ia]:
        ra, rb = ia.get(key), ib.get(key)
        row = dict(zip(keys, key, strict=True))
        differs = False
        for v in values:
            va, vb = (ra or {}).get(v), (rb or {}).get(v)
            row[f"{v} (A)"], row[f"{v} (B)"] = va, vb
            differs = differs or va != vb
        row["Changed"] = "Yes" if differs else "No"
        out.append(row)
    return out


def to_xlsx(sheets: dict[str, list[dict]]) -> bytes:
    """An Excel file in memory, one sheet per table (the page's download; nothing is written to disk)."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", name)[:31] or "Sheet")
        cols = list(rows[0]) if rows else ["(no rows)"]
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(
                [
                    (str(r.get(c))[:32000] if isinstance(r.get(c), (list, dict, set)) else r.get(c))
                    for c in cols
                ]
            )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
