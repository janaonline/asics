"""Runtime settings, read from environment variables (see .env.example)."""

import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

from asics_agent.legacy_names import env_category

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")


def _path(env_var: str, default: str) -> Path:
    path = Path(os.getenv(env_var, default))
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    enable_fallbacks: bool
    question_bank: Path
    city_register: Path
    agent_setup_dir: Path
    category: str
    memory_max_chars: int
    outputs_dir: Path
    max_concurrency: int
    check_workers: int
    http_timeout: float
    llm_call_timeout: float
    api_read_timeout: float
    user_agent: str
    max_evidence_chars: int
    assess_evidence_chars: int  # Step 1: page text the source assessor reads
    batch_answers: bool  # Step 2: send model calls as Message Batches (half price, slower)
    batch_live_up_to: int  # Step 2: a round with this many calls or fewer is sent live
    scoring_dir: Path = PROJECT_ROOT / "scoring" / "2027"  # templates, human/AI copies, results
    # The category being run (agent_setup/categories/<category>.md; see categories.py). The
    # defaults are the Parastatal category's.
    category_title: str = "Parastatal"
    scoring_code: str = "PARASTATAL"  # the scoring workbook's code (file and sheet names)
    unit: str = "parastatal"  # what is assessed: "parastatal" or "ulg"
    unit_label: str = "Parastatal"
    shared_rules: str = "shared-rules"
    agents: tuple = ()  # (role, agent name) pairs that differ from the defaults
    question_bank_sheet: str = ""
    question_columns: tuple = ()  # (our column name, the bank's column name) pairs
    scoring_workbook: Path | None = None
    scoring_templates: tuple = ()  # the team's templates, one per section (see categories.py)
    # Law/Policy questions may only use sources that took effect on or before this date (None =
    # no cut-off), and what to do with a source whose date is unknown: "confirm" or "block".
    law_cutoff: date | None = None
    undated_law_policy: str = "confirm"
    # A score of 0 needs the sources the question requires (agent_setup/categories/<name>.md,
    # `required_sources: on`; see source_requirements.py). Off for a category that does not say so.
    required_sources: bool = False
    human_verified_sources: bool = False  # see categories.py (agent_setup/categories/<name>.md)
    crawl_max_pages: int = 0  # Step 1: menu links of an agency's home page to open (0 = no crawl)
    crawl_incomplete_on_dead_link: str = "strict"  # or "lenient" (see links/crawl.py)
    # The site crawl (crawl/crawler.py): a priority pass, then breadth-first crawling of the agency's own
    # site. Off = only the menu links above. The caps are safety limits: when one is hit the crawl is
    # INCOMPLETE and says which.
    site_crawl: bool = False
    site_crawl_pages: int = (
        250  # readable pages (HTML or text PDF) kept; scans and failures do not count
    )
    site_crawl_minutes: float = 15.0  # time cap for one agency's crawl
    site_crawl_attempts: int = 600  # fetch attempts of every kind
    site_crawl_depth: int = 3  # links followed from the home page
    site_crawl_priority_pages: int = 40  # the priority pass's own page budget
    site_crawl_saturation: int = (
        30  # this many topic-free pages in a row = the topic pages are all found
    )
    site_crawl_host_requests: int = 1200  # requests to one host in one crawl, retries included
    # Pagination (crawl/pages.py find_pagers): pages followed along one list's pager, and in all per agency.
    site_crawl_pager_per_list: int = 10
    site_crawl_pager_per_agency: int = 30
    # Which pages the site crawl read become Citation Sheet rows (crawl/promote.py): at most this many per target
    # (rows already there for a target count) and this many per agency, on top of the menu rows.
    site_crawl_promote_per_target: int = 5
    site_crawl_promote_per_agency: int = 40
    # The decision crawl (planned, not wired yet): caps counted before any model sees a page. A PARENT page is an HTML
    # page the crawler opened and read the links of; a document (PDF, Excel, Word) is a child, counted apart. Each page
    # or document read later costs one decision call, so (parents + documents) x the price of a call is the ceiling.
    site_crawl_parent_pages: int = 800
    site_crawl_doc_pages: int = 100
    # The decision tool (crawl/page_decisions.py, build 5a: not plugged into the crawl yet). OFF by default. When on, the
    # site crawl uses CrawlConfig.for_decisions (limits lifted, the two caps above, `site_decisions_crawl_minutes`), every
    # page read is judged by the Gemini Decisions API, and only the pages that pass go to the source assessor. When off,
    # nothing here is read and a crawl behaves as before. Turned on with ASICS_SITE_DECISIONS=1 (the portal tick comes later).
    site_decisions: bool = False
    site_decisions_model: str = "gemini-decision-2"
    site_decisions_p_min: float = 0.5  # a (page, question) pair is kept when p_yes >= this
    # A gate question passes on almost every page (a page property, not evidence). DPG 3 is known; any other question that
    # passes on more than `gate_share` of an agency's decided pages (at least `gate_min_pages` of them) is a gate for that run.
    site_decisions_known_gates: tuple[str, ...] = ("DPG 3",)
    site_decisions_gate_share: float = 0.30
    site_decisions_gate_min_pages: int = 30
    site_decisions_max_page_tokens: int = 60_000  # a longer page is judged on its first part only (flagged "too long")
    # False (the default): the input is exactly what the offline test (run 1, variant D) sent: lean questions and the raw page text.
    # True: the agency name and the page title are put above the page text. Run 2 showed the header does not help. Not on the portal.
    site_decisions_header: bool = False
    site_decisions_thin_tokens: int = 100  # cleaned text under this = "almost no text (image only?)": no call, a person looks
    site_decisions_workers: int = 4
    site_decisions_minutes: float = 30.0  # time cap of the decision pass of one agency
    site_decisions_crawl_minutes: float = 120.0  # time cap of the crawl itself when the tool is on
    # Money caps (US$), checked BEFORE each call. Decisions: one call per page or document. Assessor: pages that were kept.
    site_decisions_budget_agency_usd: float = 2.0
    site_decisions_budget_run_usd: float = 10.0
    site_assess_budget_agency_usd: float = 3.0
    site_assess_budget_run_usd: float = 15.0
    site_decisions_keep_per_agency: int = 100  # at most this many kept pages go to the assessor
    # Which link decider ranks the links of a site crawl (crawl/decide.py). Only "rules" exists now; "model"
    # fails with a clear message. It changes nothing while site_crawl is off.
    link_decider: str = "rules"
    outputs_root: Path | None = None  # the outputs folder before the category's subfolder
    # Searches/fetches per source-finding call (Step 1). None = the agent's own max_uses.
    find_sources_max_uses: int | None = None
    # The staged fetch (links/fetch_chain.py): plain HTTP, then retries and address variants, then a
    # Chromium render, then the Wayback Machine. Off = the plain check only (the earlier behaviour).
    staged_fetch: bool = True
    # An archived copy older than this is "stale archive" and is not used (days).
    archive_max_age_days: int = 365
    # A URL that failed the whole chain is not retried for this many hours (0 = always retry).
    failure_cache_hours: float = 24.0
    # The chain's time cap in one run, in minutes (0 = none); past it links get the plain check only.
    fetch_time_cap_minutes: float = 20.0
    # Live (non-archived) copies in the shared cache are reused for this many days (links/shared_cache.py);
    # a scan-read copy never expires. 0 = no reuse.
    fetch_cache_max_age_days: int = 30
    # Scan reading (links/scan_reading.py): the most one run spends on Claude reading scanned PDFs (US$).
    # 0 = off. A document that does not fit is skipped whole and listed in Needs Attention.
    scan_reading_budget_usd: float = 3.0
    # How long Step 1 waits for a scan-reading batch (minutes) before it finishes and collects the
    # result on the next Step 1 or re-check.
    scan_batch_wait_minutes: float = 20.0
    # A question whose methodology lists a level above its Max Score (DPG 4a to 4e: 5 / 2.5 / 0 against
    # 2). off (default): nothing is guessed, a score above the Max Score is not written and the row is
    # left for a person ("scale mismatch"). on: the levels are scaled in proportion to the Max Score.
    scale_levels_to_max: bool = False
    # ... or only these questions: scale_levels_to_max: DPG 4a, DPG 4b ... in the category file
    scale_levels_questions: tuple[str, ...] = ()
    # What a zero does when a required document is not in the Citation Sheet (source_requirements.py):
    # "block" (today's behaviour): no zero. "confirm": the zero is given with a CONFIRM note, unless the
    # methodology names that document as the test. Positive scores are never blocked.
    missing_required_source_policy: str = "block"
    # strict (the default): the zero gates leave a score blank. draft: every gate lowers the confidence and
    # sets a flag, and the model always proposes its best-supported score or 0 (draft_mode.py).
    answer_mode: str = "strict"


@lru_cache
def get_settings() -> Settings:
    """Settings for the category named by ASICS_CATEGORY (default: parastatal)."""
    from asics_agent.categories import category_settings

    base = _base_settings()
    return category_settings(base, base.category)


def _base_settings() -> Settings:
    return Settings(
        model=os.getenv("ASICS_MODEL", "claude-sonnet-5-5"),
        effort=os.getenv("ASICS_EFFORT", "medium"),
        enable_fallbacks=os.getenv("ASICS_ENABLE_FALLBACKS", "true").lower() == "true",
        question_bank=_path(
            "ASICS_QUESTION_BANK", "data/question_banks/Parastatal_ASICS_Question_Bank.xlsx"
        ),
        city_register=_path("ASICS_CITY_REGISTER", "data/cities/ASICS_Cities_and_Parastatals.xlsx"),
        outputs_dir=_path("ASICS_OUTPUTS_DIR", "outputs"),
        agent_setup_dir=_path("ASICS_AGENT_SETUP_DIR", "agent_setup"),
        category=env_category(),
        memory_max_chars=int(os.getenv("ASICS_MEMORY_MAX_CHARS", "20000")),
        max_concurrency=int(os.getenv("ASICS_MAX_CONCURRENCY", "4")),
        check_workers=int(os.getenv("ASICS_CHECK_WORKERS", "3")),
        http_timeout=float(os.getenv("ASICS_HTTP_TIMEOUT", "30")),
        llm_call_timeout=float(os.getenv("ASICS_LLM_CALL_TIMEOUT", "900")),
        api_read_timeout=float(os.getenv("ASICS_API_READ_TIMEOUT", "300")),
        # A browser-like agent that also names this tool, so a site's owner can tell who is reading.
        user_agent=os.getenv(
            "ASICS_USER_AGENT",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/129.0 Safari/537.36 ASICS-link-check/1.0",
        ),
        find_sources_max_uses=int(os.getenv("ASICS_FIND_SOURCES_MAX_USES") or 0) or None,
        max_evidence_chars=int(os.getenv("ASICS_MAX_EVIDENCE_CHARS", "60000")),
        assess_evidence_chars=int(os.getenv("ASICS_ASSESS_EVIDENCE_CHARS", "15000")),
        site_decisions=os.getenv("ASICS_SITE_DECISIONS", "").strip().lower() in ("1", "true", "yes", "on"),
        site_decisions_header=os.getenv("ASICS_SITE_DECISIONS_HEADER", "").strip().lower() in ("1", "true", "yes", "on"),
        site_decisions_budget_agency_usd=float(os.getenv("ASICS_SITE_DECISIONS_BUDGET_AGENCY_USD", "2.0")),
        site_decisions_budget_run_usd=float(os.getenv("ASICS_SITE_DECISIONS_BUDGET_RUN_USD", "10.0")),
        site_assess_budget_agency_usd=float(os.getenv("ASICS_SITE_ASSESS_BUDGET_AGENCY_USD", "3.0")),
        site_assess_budget_run_usd=float(os.getenv("ASICS_SITE_ASSESS_BUDGET_RUN_USD", "15.0")),
        site_decisions_keep_per_agency=int(os.getenv("ASICS_SITE_DECISIONS_KEEP_PER_AGENCY", "100")),
        batch_answers=os.getenv("ASICS_STEP2_BATCH", "true").strip().lower()
        not in ("0", "false", "no", "off"),
        batch_live_up_to=int(os.getenv("ASICS_STEP2_BATCH_LIVE_UP_TO", "5")),
        scoring_dir=_path("ASICS_SCORING_DIR", "scoring/2027"),
    )
