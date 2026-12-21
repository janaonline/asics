"""Domain models shared by every agent."""

import hashlib
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from asics_agent.parastatal_types import canonical_type, known_type

# A type code from parastatal_types.py (or ULG_TYPE for the ULG unit); checked on `Parastatal`.
ParastatalType = str

Accessibility = Literal["Public", "Not human-verified"]
VerificationStatus = Literal["Verified", "Not verified", "Human Verification Required"]
Provenance = Literal[
    "phase1_citation_sheet", "web_search", "fetched_page", "research_team", "website_check"
]
# "website_check": the agency's home page, taken from the register or from our own website check
# (agents/parastatal_discovery.py), not from a search.
FoundBy = Literal["Agent", "Your team"]

# What the AI is told next to a source a person has checked (Citation Sheet "Human-Verified?")
HUMAN_VERIFIED_MARK = "HUMAN-VERIFIED: a person confirmed this source for this agency"

ANSWER_CLASSES = ("A1", "A2", "R", "P", "M", "Needs review")  # where an answer lives
# How sure the answer is. Draft mode (draft_mode.py) writes High = sure, Medium = probably, Needs confirmation =
# please check; "Low" is the earlier word and is still read (it means Needs confirmation).
CONFIDENCES = ("High", "Medium", "Needs confirmation", "Low")

AnswerStatus = Literal[
    "Answered — Verified Source",
    "Answered — Human-Verified Source",
    "Partially Answered",
    "Insufficient Evidence",
    "Human Verification Required",
    "Computed from Sub-indicators",
    "Not Applicable",
    "Not Yet Assessed",
]


class Question(BaseModel):
    id: str  # normalised, e.g. "DPG 5a"
    raw_id: str  # as written in the question bank
    row: int  # row in the Question Bank sheet
    pillar: str  # e.g. "UPD"
    pillar_name: str
    text: str
    tag: Literal["MQ", "SQ"]
    max_score: float | None = None
    assessment_level: str | None = None
    unit: str | None = None
    applicability: str = ""
    methodology: str = ""
    evidence_requirement: str = ""
    rationale: str = ""
    # Columns the bank has that we don't use (a bank may gain columns later); kept, not dropped
    extra: dict[str, str] = Field(default_factory=dict)
    parent_id: str | None = None
    children: list[str] = Field(default_factory=list)

    @property
    def is_rollup(self) -> bool:
        """MQs with sub-questions are computed from them, not researched directly."""
        return self.tag == "MQ" and bool(self.children)


class WebsiteCheck(BaseModel):
    """How much a candidate website can be trusted as the parastatal's official site."""

    url: str
    score: int = 0  # 0-100
    band: Literal["Official", "Probably official", "Not confirmed"] = "Not confirmed"
    reasons: list[str] = Field(default_factory=list)  # e.g. "gov.in domain (+40)"
    opens: bool = False
    # Stage 2b: is the site proven to be THIS agency's? (links/trust.py, `website_proof`)
    # the agency's name (or short name) is in the page title, a heading or the footer
    name_proof: bool = False
    name_proof_page: str = ""  # the page whose title, heading, footer or owner line gave the proof
    # a fetched government page names the agency next to a link to this site
    named_backlink: bool = False
    status: Literal["proposed", "confirmed"] = "proposed"
    status_reason: str = ""  # why it is only proposed ("" when confirmed)
    # the address was not returned by a search or fetch: it came from a lead (e.g. page text)
    lead: bool = False

    @property
    def summary(self) -> str:
        return f"{self.score}/100 ({self.band}): " + "; ".join(self.reasons)


class Parastatal(BaseModel):
    id: str
    name: str
    type: ParastatalType
    revenue_raising: bool = False
    capex_mandate: bool = False
    has_annual_budget: bool = True
    has_chief_executive: bool = True
    notes: str = ""
    aliases: list[str] = Field(
        default_factory=list
    )  # other spellings (the register's "Other names")
    include: bool = True  # the research team's decision in the Sources workbook
    team_notes: str = ""  # the research team's own notes, never overwritten
    # Filled in by the parastatal discovery agent
    found_by: FoundBy = "Your team"
    governing_act: str = ""
    current_status: str = ""
    why_included: str = ""  # why the agent thinks it serves this city
    official_website: str = ""
    # "confirmed" (proven by our own check, or confirmed by a person) or "proposed" (a person should
    # confirm); "" when there is no official website. The Parastatals sheet's last column.
    website_status: Literal["", "proposed", "confirmed"] = ""
    website_check: WebsiteCheck | None = None
    other_websites: list[WebsiteCheck] = Field(default_factory=list)

    @field_validator("type", mode="before")
    @classmethod
    def _type_code(cls, value):
        """Old names (water_supply_board, "Water supply board"...) are read as the current ones."""
        if not isinstance(value, str):
            return value
        code = canonical_type(value)
        if not known_type(code):
            raise ValueError(f"unknown parastatal type {value!r}")
        return code


class CityConfig(BaseModel):
    slug: str
    name: str
    state: str
    ulg: str
    aliases: list[str] = Field(default_factory=list)  # other spellings, e.g. Bangalore
    parastatals: list[Parastatal] = Field(default_factory=list)  # optional: known to the team


class RunContext(BaseModel):
    run_id: str
    city: str
    city_name: str
    state_name: str
    ulg: str
    workspace: str  # the city's folder: Sources workbook, evidence, answer runs
    output_dir: str  # where this run writes its files
    cache_dir: str  # saved copies and extracted text of sources (shared by both steps)


class AccessCheck(BaseModel):
    url: str
    status_code: int | None = None
    final_url: str | None = None
    content_type: str | None = None
    words: int = 0
    accessibility: Accessibility = "Not human-verified"
    verification_status: VerificationStatus = "Not verified"
    reasons: list[str] = Field(default_factory=list)
    content_path: str | None = None  # extracted text, used by the agents
    snapshot_path: str | None = None  # the page/PDF exactly as downloaded, for reviewers
    checked_at: str = ""
    # How the copy was obtained (links/fetch_chain.py): "plain HTTP", "browser-rendered",
    # "certificate not verified", "ARCHIVED yyyy-mm-dd" ... joined with "; ". "" = not opened.
    copy_type: str = ""
    archived_on: str = ""  # ISO date of the Wayback snapshot, for an archived copy
    stale_archive: bool = False  # the snapshot is older than archive_max_age_days
    failure: str = ""  # why the plain check failed (see accessibility.FAILURES), "" if it opened
    stages: list[str] = Field(default_factory=list)  # what each stage of the fetch chain did
    not_retried: bool = False  # the chain did not run again: failure cache or the run's time cap
    # The PDF as downloaded, kept in memory only when it could not be read (a scan or a damaged file),
    # so scan_reading.py can repair it or have Claude read it. Never saved with the check.
    pdf_bytes: bytes | None = Field(default=None, exclude=True, repr=False)
    # The HTML of a page that opened but had too little text to keep as a copy ("too_short"), in memory
    # only, so the site crawl can still follow its links (crawl/crawler.py). Never saved with the check.
    page_html: str | None = Field(default=None, exclude=True, repr=False)


ALL_PARASTATALS = "All parastatals"


class Source(BaseModel):
    citation_id: str = ""  # e.g. "BWSSB-07"; assigned when the Sources workbook is written
    parastatal_id: str  # or ALL_PARASTATALS for a source that applies to every parastatal
    title: str
    url: str
    source_type: str = ""
    useful_for: str = ""
    question_ids: list[str] = Field(default_factory=list)
    accessibility: Accessibility = "Not human-verified"
    current_status: str = "Unknown"
    verification_status: VerificationStatus = "Not verified"
    authority_score: float = 0
    provenance: Provenance = "web_search"
    found_by: FoundBy = "Agent"
    use_for_answers: bool = True  # the research team's decision in the Sources workbook
    team_notes: str = ""  # the research team's own notes, never overwritten
    notes: str = ""
    content_path: str | None = None
    snapshot_path: str | None = None
    checked_at: str = ""
    # How the saved copy was obtained (the Citation Sheet's last column, "Copy Type"); see AccessCheck.
    copy_type: str = ""
    archived_on: str = ""
    # When the cited text or version took effect (or its "amended up to" date): not the page's
    # "last updated" and not checked_at. And whether that is on or before the Law/Policy cut-off:
    # ok | later | unknown | Bill-draft (see cutoff.py). Both optional: old Citation Sheets lack them.
    effective_date: str = ""
    cutoff_check: str = ""
    # True when the team verified this row from a copy they saved by hand (evidence/manual/)
    team_saved_copy: bool = False
    # A person has already checked this source (the "Human-Verified?" column, the last of the
    # Citation Sheet). Step 1 still opens and saves it and Steps 2 and 3 still quote it: the flag
    # is never proof that a provision exists or is absent. Step 1 never changes or clears it.
    human_verified: bool = False
    # The optional Citation Sheet column "Copy Checked?": a person compared a "check transcription" copy with the
    # original, which lets that copy support a zero (links/marks.py). Read, never written by the AI.
    copy_checked: bool = False

    @property
    def key(self) -> str:
        return hashlib.sha1(f"{self.parastatal_id}|{self.url}".encode()).hexdigest()[:12]


class Answer(BaseModel):
    parastatal_id: str
    question_id: str
    answer: str = ""
    proposed_score: float | None = None
    status: AnswerStatus = "Insufficient Evidence"
    # Read from the start of the model's notes (agents/sections/base.py); blank if not valid
    answer_class: str = ""  # A1 | A2 | R | P | M | Needs review
    confidence: str = ""  # High | Medium | Needs confirmation (earlier runs: High | Medium | Low)
    rubric_band: str = ""
    citation_id: str = ""  # the Citation Sheet row the answer relies on
    citation: str = ""  # source title and the section/page used
    citation_url: str = ""
    evidence_excerpt: str = ""
    source_used: Literal["Citation Sheet", "Sub-indicators", "None"] = "None"
    notes: str = ""
    blank_reason: str = (
        ""  # why the score is blank: one of reason_codes.REASON_CODES ("" = score given)
    )
    missing_evidence: str = ""  # when unanswered: what kind of source would answer it
    # Draft mode (draft_mode.py): what supports the score, how to review it and in what order
    what_i_checked: str = ""  # sources read, index searches, crawl state, missing or archived documents
    review_priority: int | None = None  # 1 = check first; None = no review needed
    review_reason: str = ""  # why the confidence is not higher
    to_check: str = ""  # exactly what to look at: pages, documents, search terms
    # Help a reviewer find the evidence quickly
    where_to_find: str = ""  # e.g. "Page 12" or "Under the heading 'Section 16 ...'"
    search_phrase: str = ""  # words to search for with Ctrl+F / Cmd+F
    snapshot_path: str = ""  # saved copy of the source as it was when checked
    memory_used: list[str] = Field(default_factory=list)  # team memory notes given to the model


class Issue(BaseModel):
    """A problem or note found during a run.

    `audience="team"` messages are written in plain language and shown to the research
    team; everything else only appears in the Technical Log for developers.
    """

    phase: str
    severity: Literal["error", "warning", "info"]
    message: str
    ref: str | None = None
    audience: Literal["team", "developer"] = "developer"
