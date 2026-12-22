"""ASICS categories (Parastatal, ULG…): each one is a settings file in
agent_setup/categories/<name>.md, and every category runs the same three steps:

  Step 1  find sources    the units to assess, their official websites, the Citation Sheet
  Step 2  answer          every question, from the reviewed Citation Sheet only
  Step 3  score           every question, from its Step 2 answer and citation

What differs between categories is configuration, not code:

  question bank   which workbook (and sheet), and how its columns are named
  unit            what is assessed in a city: "parastatal" (the agencies Step 1 discovers)
                  or "ulg" (the urban local government itself: one unit per city)
  agents          which agent does each job in each step (agent_setup/agents/<name>.md),
                  so a category can have its own prompts, skills and tools
  shared_rules    the rules every agent of the category gets (agent_setup/prompts/<name>.md)
  outputs         where its city folders go (inside the outputs folder)
  scoring         its scoring workbook (scoring/2027/templates/…)

`category_settings(settings, name)` returns the settings a run of that category uses.

UPD, SC and DPG are sections inside a category's question bank, not categories.
"""

import dataclasses
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from asics_agent.legacy_names import canonical_category, canonical_unit, old_folders, pick_dir
from asics_agent.models import Issue

FOLDER = "categories"
UNITS = {"parastatal": "Parastatal", "ulg": "ULG"}
ULG_UNIT_ID = "ULG"  # the unit ID when the ULG (the city's urban local government) is assessed
# role -> (step, default agent). A category may name its own agent for any role.
ROLES = {
    "discover": (1, "parastatal-discovery"),  # only for unit: parastatal
    "profile": (1, "website-profiler"),
    "sources": (1, "citation-builder"),
    "assess": (1, "source-assessor"),
    "bank_review": (0, "question-bank-reviewer"),
    "answer": (2, "answer-writer"),
    "score": (3, "question-scorer"),
}
_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


@dataclass(frozen=True)
class Category:
    name: str  # "parastatal"
    title: str  # "Parastatal"
    scoring_code: str  # "PARASTATAL": scoring workbook sheet names, file names
    unit: str = "parastatal"
    question_bank: str = ""
    question_bank_sheet: str = ""
    question_columns: dict = field(default_factory=dict)
    outputs: str = "."
    scoring_workbook: str = ""
    # The team's scoring templates (one file per section: UPD, SC, DPG). A category with these
    # is scored in copies of them (scoring/template_scoring.py); without, in `scoring_workbook`.
    scoring_templates: tuple = ()
    # Law/Policy cut-off (ISO date, "" = none) and how to treat a source with no date (cutoff.py)
    law_cutoff: str = ""
    undated_law_policy: str = "confirm"
    # "on": a score of 0 needs the sources the question requires (source_requirements.py). Off by
    # default, so a category without this line (ULG) works as before.
    required_sources: bool = False
    # "on": a source a person has verified (the Citation Sheet's "Human-Verified?" column) is marked
    # for the AI, pinned among the sources it reads, and shows in the answer status and the compare
    # split. The column itself is always read, kept and written, whatever this says.
    human_verified_sources: bool = False
    # Step 1 opens up to this many menu links of an agency's home page (links/crawl.py); 0 = off.
    crawl_max_pages: int = 0
    # "strict": any menu link that did not open makes the crawl incomplete. "lenient": a dead link
    # whose text and address name no topic word is ignored (links/crawl.py).
    crawl_incomplete_on_dead_link: str = "strict"
    # The site crawl and its safety limits (crawl/crawler.py); see config.Settings.
    # Which link decider ranks links ("rules", or "off" = the old ranking); see crawl/decide.py.
    link_decider: str = "rules"
    site_crawl: bool = False
    site_crawl_pages: int = 250
    site_crawl_minutes: float = 15.0
    site_crawl_attempts: int = 600
    site_crawl_depth: int = 3
    site_crawl_priority_pages: int = 40
    site_crawl_saturation: int = 30
    site_crawl_host_requests: int = 1200
    site_crawl_pager_per_list: int = 10
    site_crawl_pager_per_agency: int = 30
    site_crawl_promote_per_target: int = 5
    site_crawl_promote_per_agency: int = 40
    site_crawl_parent_pages: int = 800  # decision crawl caps (see config.Settings); not read by the crawler yet
    site_crawl_doc_pages: int = 100
    # The staged fetch (links/fetch_chain.py) and its limits; see config.Settings.
    staged_fetch: bool = True
    archive_max_age_days: int = 365
    failure_cache_hours: float = 24.0
    fetch_time_cap_minutes: float = 20.0
    fetch_cache_max_age_days: int = 30
    scan_reading_budget_usd: float = 3.0
    scan_batch_wait_minutes: float = 20.0
    scale_levels_to_max: bool = False
    scale_levels_questions: tuple[str, ...] = ()
    missing_required_source_policy: str = "block"
    answer_mode: str = "strict"  # strict | draft (see draft_mode.py)
    shared_rules: str = "shared-rules"
    agents: dict = field(default_factory=dict)  # role -> agent name
    description: str = ""
    path: Path | None = None

    @property
    def unit_label(self) -> str:
        return UNITS.get(self.unit, self.unit)

    def agent(self, role: str) -> str:
        return self.agents.get(role) or ROLES[role][1]


def _switch(value) -> bool:
    """A yes/no setting written as on/off, yes/no or true/false (YAML reads on and off as booleans)."""
    return str(value).strip().lower() in ("on", "true", "yes", "1")


def _scale_setting(value) -> tuple[bool, tuple[str, ...]]:
    """scale_levels_to_max: off | on | a list of question codes ("DPG 4a, DPG 4b"): (all, only these)."""
    if isinstance(value, list | tuple):
        return False, tuple(str(v).strip() for v in value if str(v).strip())
    text = str(value if value is not None else "").strip()
    if text.lower() in ("", "off", "false", "no", "0", "none"):
        return False, ()
    if text.lower() in ("on", "true", "yes", "1", "all"):
        return True, ()
    return False, tuple(p.strip() for p in re.split(r"[,;]", text) if p.strip())


def _policy(value) -> str:
    """missing_required_source_policy: block (the default) or confirm."""
    return "confirm" if str(value).strip().lower() == "confirm" else "block"


def _answer_mode(value) -> str:
    """answer_mode: strict (the default) or draft."""
    return "draft" if str(value).strip().lower() == "draft" else "strict"


def _decider(value) -> str:
    """link_decider: "rules" (default) or "off". YAML reads a bare `off` as False, so that counts as off."""
    if value is False:
        return "off"
    return str(value or "rules").strip().lower()


def _count(value) -> int:
    """A whole number setting, 0 when missing or not a number."""
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _number(value, default: float) -> float:
    """A number setting (hours, minutes, days), `default` when missing or not a number; never negative."""
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return default


def _parse(path: Path) -> Category:
    text = path.read_text(encoding="utf-8")
    match = _FRONT.match(text)
    meta = yaml.safe_load(match.group(1)) if match else {}
    if not isinstance(meta, dict):
        raise ValueError("the settings block at the top must be 'key: value' lines")
    agents = {}
    for step in (meta.get("steps") or {}).values():
        agents.update({k: str(v) for k, v in (step or {}).items() if v})
    name = canonical_category(str(meta.get("name") or path.stem))
    return Category(
        name=name,
        title=str(meta.get("title") or name.title()),
        scoring_code=str(meta.get("scoring_code") or meta.get("code") or name.upper()),
        unit=canonical_unit(str(meta.get("unit") or "parastatal")),
        question_bank=str(meta.get("question_bank") or ""),
        question_bank_sheet=str(meta.get("question_bank_sheet") or ""),
        question_columns=dict(meta.get("question_columns") or {}),
        outputs=str(meta.get("outputs") or "."),
        scoring_workbook=str(meta.get("scoring_workbook") or ""),
        scoring_templates=tuple(str(t) for t in (meta.get("scoring_templates") or [])),
        law_cutoff=str(meta.get("law_cutoff") or ""),
        undated_law_policy=str(meta.get("undated_law_policy") or "confirm").strip().lower(),
        required_sources=_switch(meta.get("required_sources")),
        human_verified_sources=_switch(meta.get("human_verified_sources")),
        crawl_max_pages=_count(meta.get("crawl_max_pages")),
        crawl_incomplete_on_dead_link=str(meta.get("crawl_incomplete_on_dead_link") or "strict")
        .strip()
        .lower(),
        link_decider=_decider(meta.get("link_decider")),
        site_crawl=_switch(meta.get("site_crawl", "off")),
        site_crawl_pages=int(_number(meta.get("site_crawl_pages"), 250)),
        site_crawl_minutes=_number(meta.get("site_crawl_minutes"), 15.0),
        site_crawl_attempts=int(_number(meta.get("site_crawl_attempts"), 600)),
        site_crawl_depth=int(_number(meta.get("site_crawl_depth"), 3)),
        site_crawl_priority_pages=int(_number(meta.get("site_crawl_priority_pages"), 40)),
        site_crawl_saturation=int(_number(meta.get("site_crawl_saturation"), 30)),
        site_crawl_host_requests=int(_number(meta.get("site_crawl_host_requests"), 1200)),
        site_crawl_pager_per_list=int(_number(meta.get("site_crawl_pager_per_list"), 10)),
        site_crawl_pager_per_agency=int(_number(meta.get("site_crawl_pager_per_agency"), 30)),
        site_crawl_promote_per_target=int(_number(meta.get("site_crawl_promote_per_target"), 5)),
        site_crawl_promote_per_agency=int(_number(meta.get("site_crawl_promote_per_agency"), 40)),
        site_crawl_parent_pages=int(_number(meta.get("site_crawl_parent_pages"), 800)),
        site_crawl_doc_pages=int(_number(meta.get("site_crawl_doc_pages"), 100)),
        staged_fetch=_switch(meta.get("staged_fetch", "on")),
        archive_max_age_days=int(_number(meta.get("archive_max_age_days"), 365)),
        failure_cache_hours=_number(meta.get("failure_cache_hours"), 24.0),
        fetch_time_cap_minutes=_number(meta.get("fetch_time_cap_minutes"), 20.0),
        fetch_cache_max_age_days=int(_number(meta.get("fetch_cache_max_age_days"), 30)),
        scan_reading_budget_usd=_number(meta.get("scan_reading_budget_usd"), 3.0),
        scan_batch_wait_minutes=_number(meta.get("scan_batch_wait_minutes"), 20.0),
        scale_levels_to_max=_scale_setting(meta.get("scale_levels_to_max"))[0],
        scale_levels_questions=_scale_setting(meta.get("scale_levels_to_max"))[1],
        missing_required_source_policy=_policy(meta.get("missing_required_source_policy")),
        answer_mode=_answer_mode(meta.get("answer_mode")),
        shared_rules=str(meta.get("shared_rules") or "shared-rules"),
        agents=agents,
        description=text[match.end() :].strip() if match else text.strip(),
        path=path,
    )


def load_categories(root: Path) -> tuple[dict[str, Category], list[Issue]]:
    """{name: Category} from agent_setup/categories/*.md, and problems found in them."""
    categories, issues = {}, []
    for path in sorted((root / FOLDER).glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        where = f"agent_setup/{FOLDER}/{path.name}"
        try:
            v = _parse(path)
        except (ValueError, yaml.YAMLError) as exc:
            issues.append(_issue(f"{where}: settings block can't be read ({exc})."))
            continue
        if v.law_cutoff and _cutoff_date(v.law_cutoff) is None:
            issues.append(_issue(f"{where}: law_cutoff must be a date like 2026-08-31."))
        if v.undated_law_policy not in ("confirm", "block"):
            issues.append(_issue(f"{where}: undated_law_policy must be confirm or block."))
        if v.crawl_incomplete_on_dead_link not in ("strict", "lenient"):
            issues.append(
                _issue(f"{where}: crawl_incomplete_on_dead_link must be strict or lenient.")
            )
        if v.unit not in UNITS:
            issues.append(_issue(f"{where}: unit must be one of {', '.join(UNITS)}."))
        for role in v.agents:
            if role not in ROLES:
                issues.append(_issue(f"{where}: unknown job '{role}' (known: {', '.join(ROLES)})."))
        for role in ROLES:
            if role == "discover" and v.unit != "parastatal":
                continue
            if not (root / "agents" / f"{v.agent(role)}.md").exists():
                issues.append(
                    _issue(
                        f"{where}: agent '{v.agent(role)}' ({role}) has no file "
                        f"agent_setup/agents/{v.agent(role)}.md."
                    )
                )
        if not (root / "prompts" / f"{v.shared_rules}.md").exists():
            issues.append(
                _issue(
                    f"{where}: shared_rules '{v.shared_rules}' has no file "
                    f"agent_setup/prompts/{v.shared_rules}.md."
                )
            )
        categories[v.name] = v
    return categories, issues


def _issue(message: str) -> Issue:
    return Issue(phase="initial_checks", severity="error", message=message, audience="team")


def _resolve(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def category_settings(settings, name: str):
    """The settings for a run of category `name`. Without a settings file, the category
    runs as before (Parastatal defaults)."""
    from asics_agent.config import PROJECT_ROOT

    name = canonical_category(name)
    found, _ = load_categories(settings.agent_setup_dir)
    v = found.get(name)
    if v is None:
        return dataclasses.replace(
            settings,
            category=name,
            outputs_root=settings.outputs_root or settings.outputs_dir,
        )
    root = settings.outputs_root or settings.outputs_dir
    outputs = (
        pick_dir(root, v.outputs, *old_folders(v.name)) if v.outputs not in ("", ".") else root
    )
    return dataclasses.replace(
        settings,
        outputs_root=root,
        category=v.name,
        category_title=v.title,
        scoring_code=v.scoring_code,
        unit=v.unit,
        unit_label=v.unit_label,
        shared_rules=v.shared_rules,
        agents=tuple(sorted(v.agents.items())),
        question_bank=_resolve(PROJECT_ROOT, v.question_bank)
        if v.question_bank
        else settings.question_bank,
        question_bank_sheet=v.question_bank_sheet,
        question_columns=tuple(sorted(v.question_columns.items())),
        outputs_dir=outputs,
        scoring_workbook=_resolve(PROJECT_ROOT, v.scoring_workbook) if v.scoring_workbook else None,
        scoring_templates=tuple(_resolve(PROJECT_ROOT, t) for t in v.scoring_templates),
        law_cutoff=_cutoff_date(v.law_cutoff),
        undated_law_policy=v.undated_law_policy
        if v.undated_law_policy in ("confirm", "block")
        else "confirm",
        required_sources=v.required_sources,
        human_verified_sources=v.human_verified_sources,
        crawl_max_pages=v.crawl_max_pages,
        crawl_incomplete_on_dead_link=v.crawl_incomplete_on_dead_link
        if v.crawl_incomplete_on_dead_link in ("strict", "lenient")
        else "strict",
        link_decider=v.link_decider if v.link_decider in ("rules", "off") else "rules",
        site_crawl=v.site_crawl,
        site_crawl_pages=v.site_crawl_pages,
        site_crawl_minutes=v.site_crawl_minutes,
        site_crawl_attempts=v.site_crawl_attempts,
        site_crawl_depth=v.site_crawl_depth,
        site_crawl_priority_pages=v.site_crawl_priority_pages,
        site_crawl_saturation=v.site_crawl_saturation,
        site_crawl_host_requests=v.site_crawl_host_requests,
        site_crawl_pager_per_list=v.site_crawl_pager_per_list,
        site_crawl_pager_per_agency=v.site_crawl_pager_per_agency,
        site_crawl_promote_per_target=v.site_crawl_promote_per_target,
        site_crawl_promote_per_agency=v.site_crawl_promote_per_agency,
        site_crawl_parent_pages=v.site_crawl_parent_pages,
        site_crawl_doc_pages=v.site_crawl_doc_pages,
        staged_fetch=v.staged_fetch,
        archive_max_age_days=v.archive_max_age_days,
        failure_cache_hours=v.failure_cache_hours,
        fetch_time_cap_minutes=v.fetch_time_cap_minutes,
        fetch_cache_max_age_days=v.fetch_cache_max_age_days,
        scan_reading_budget_usd=v.scan_reading_budget_usd,
        scan_batch_wait_minutes=v.scan_batch_wait_minutes,
        scale_levels_to_max=v.scale_levels_to_max,
        scale_levels_questions=v.scale_levels_questions,
        missing_required_source_policy=v.missing_required_source_policy,
        answer_mode=_answer_mode(os.environ.get("ASICS_ANSWER_MODE") or v.answer_mode),
    )


def _cutoff_date(text: str):
    """The Law/Policy cut-off from a category file (YYYY-MM-DD), or None when it is empty or not a date."""
    from datetime import date

    try:
        return date.fromisoformat(text.strip()) if text.strip() else None
    except ValueError:
        return None


def agent_for(settings, role: str) -> str:
    """The agent that does `role` in this category (its settings file, else the default)."""
    return dict(getattr(settings, "agents", ()) or ()).get(role) or ROLES[role][1]


def load_bank(settings):
    """The category's question bank, read with its sheet and column names."""
    from asics_agent.question_bank import load_question_bank

    return load_question_bank(
        settings.question_bank,
        getattr(settings, "question_bank_sheet", "") or None,
        dict(getattr(settings, "question_columns", ()) or ()),
    )
