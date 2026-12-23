"""Sub-agent 2 — Parastatal discovery.

The agent works out for itself which parastatals serve the city (the research team's list,
if any, is only a starting point), then profiles each one in parallel:

  discover ──▶ profile_parastatal × parastatal ──▶ finish

Profiling establishes the governing Act, status and chief-executive/budget facts, and finds
the official website. Every candidate website is opened and rated by the website trust check
(links/trust.py); the best one scoring "Probably official" or better becomes the official
website, and research continues either way.
"""

import re
from pathlib import Path
from typing import Literal, TypedDict
from urllib.parse import urlparse

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field, field_validator

from asics_agent import run_state
from asics_agent.agent_setup import MemoryScope
from asics_agent.agents.common import (
    CandidateSource,
    applicability_matrix,
    memory_note,
    selected_questions,
    vet_source,
)
from asics_agent.agents.state import MasterState
from asics_agent.categories import ULG_UNIT_ID, agent_for
from asics_agent.links.english_page import english_pages_for_run
from asics_agent.links.fetch_chain import check_url_staged
from asics_agent.links.trust import (
    best_official,
    host_of,
    is_official_host,
    rate_website,
    website_status,
)
from asics_agent.llm import CallFailed, call_json
from asics_agent.models import Issue, Parastatal, Question, RunContext
from asics_agent.parastatal_types import FALLBACK_TYPE, TYPE_CODES, ULG_TYPE, canonical_type
from asics_agent.progress import report
from asics_agent.run_options import current_options
from asics_agent.services import Services

MAX_CANDIDATES = 4

_FILE_LIKE = re.compile(
    r"\.(pdf|docx?|xlsx?|pptx?|zip|rar|jpe?g|png|csv)$|/(assets|uploads|wp-content)/", re.I
)


def home_page_url(url: str) -> str:
    """The home page of an address. A file or a deep link is cut back to the site's root. One short path
    such as /en or /english is kept (many state portals keep their home page there)."""
    text = (url or "").strip()
    if text and "://" not in text and " " not in text and "." in text.split("/")[0]:
        text = "https://" + text  # a domain read as plain text
    try:
        parts = urlparse(text)
    except ValueError:
        return text
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return text
    segments = [x for x in parts.path.split("/") if x]
    if _FILE_LIKE.search(parts.path) or len(segments) > 1 or parts.query:
        return f"{parts.scheme}://{parts.netloc}/"
    return text


class DiscoveredSite(BaseModel):
    """A home page the discovery search offers for one agency. Only a candidate: our own check decides."""

    url: str
    seen_in: str = ""


class Discovered(BaseModel):
    id: str
    name: str
    type: str = "other"
    revenue_raising: bool | None = None
    capex_mandate: bool | None = None
    why_included: str = ""
    evidence_urls: list[str] = Field(default_factory=list)
    candidate_websites: list[DiscoveredSite] = Field(default_factory=list)
    # "needs_review": a test could not be decided; listed but not ticked for the team to decide.
    status: Literal["eligible", "needs_review"] = "eligible"

    @field_validator("candidate_websites", mode="before")
    @classmethod
    def _sites(cls, value):
        """A plain address is accepted as well as {url, seen_in}; anything else is dropped."""
        out = []
        for item in value or []:
            if isinstance(item, str) and item.strip():
                out.append({"url": item.strip()})
            elif isinstance(item, dict) and str(item.get("url") or "").strip():
                out.append(item)
        return out

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, value):
        """A missing status is eligible; an unrecognised one is never auto-ticked."""
        if value is None:
            return "eligible"
        text = str(value).strip().lower().replace(" ", "_").replace("-", "_")
        return text if text in {"eligible", "needs_review"} else "needs_review"


class DiscoverReply(BaseModel):
    parastatals: list[Discovered] = Field(default_factory=list)
    notes: str = ""


class ProfileReply(BaseModel):
    governing_act: str | None = None
    current_status: str = "Unknown"
    has_chief_executive: bool | None = None
    has_annual_budget: bool | None = None
    candidate_websites: list[str] = Field(default_factory=list)
    government_pages_checked: list[str] = Field(default_factory=list)
    notes: str = ""


class DiscoveryInput(TypedDict, total=False):
    run: RunContext
    questions: dict[str, Question]
    known_parastatals: list[Parastatal]  # from the city register / an earlier Sources workbook
    only_parastatals: list[str] | None
    only_pillars: list[str] | None
    only_questions: list[str] | None
    skip_research: bool
    repeat_run: bool  # the city already has a Sources workbook


class ProfileTask(TypedDict, total=False):
    run: RunContext
    parastatal: Parastatal
    official_pages: list[tuple[str, str]]


def _team(severity: str, message: str, ref: str | None) -> Issue:
    return Issue(
        phase="parastatal_checks", severity=severity, message=message, ref=ref, audience="team"
    )


def _clean_id(value: str, name: str) -> str:
    pid = re.sub(r"[^A-Z0-9]", "", value.upper())
    return pid or "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).upper()[:8]


def _same(a: Parastatal, b: Parastatal) -> bool:
    norm = lambda s: re.sub(r"[^a-z]", "", s.lower())  # noqa: E731
    return a.id == b.id or norm(a.name) == norm(b.name)


def building_on_earlier(state: MasterState) -> bool:
    """A repeat Step 1 run that keeps what the city's Sources workbook already has."""
    return bool(state.get("repeat_run")) and not current_options().full_refresh


def check_candidates(
    services: Services,
    run: RunContext,
    p: Parastatal,
    addresses: list[str],
    tool_urls: set[str],
    official_pages: list[tuple[str, str]],
    *,
    skip_hosts: set[str] = frozenset(),
) -> list:
    """Open and rate each candidate home page with our own HTTP check (no model, no search). An address
    cut back to its home page. An address no search or fetch returned is only a lead (for example one read
    in the text of a page that is not official): our own check decides, and the page that mentioned it is
    never cited."""
    checks, seen = [], set(skip_hosts)
    for original in addresses:
        url = home_page_url(original)
        if not url or host_of(url) in seen or len(checks) >= MAX_CANDIDATES:
            continue
        seen.add(host_of(url))
        lead = original not in tool_urls and url not in tool_urls
        report(p.id, f"Checking {'lead' if lead else 'candidate'} website {url}")
        access = check_url_staged(
            url,
            services.http,
            Path(run.cache_dir),
            services.settings.user_agent,
            settings=services.settings,
        )
        check = rate_website(
            url,
            access,
            p.id,
            p.name,
            official_pages,
            aliases=p.aliases,
            city=run.city_name,
            english_pages=english_pages_for_run(url, access, services, run),
        )
        if lead:
            check.lead = True
            check.reasons.append(
                "Found only as a lead (no search or fetch returned this address); our own check "
                "above is what counts"
            )
        checks.append(check)
    return checks


def set_website(p: Parastatal, checks: list, earlier_site: str = "", earlier_status: str = ""):
    """Choose the agency's website from the checks and set its fields. Returns (best, why proposed)."""
    checks = sorted(checks, key=lambda c: c.score, reverse=True)
    best = best_official(checks)
    p.website_check = best or (checks[0] if checks else None)
    p.other_websites = [c for c in checks if c is not p.website_check]
    p.official_website = best.url if best else ""
    p.website_status, reason = website_status(best, checks)
    if best and earlier_status == "confirmed" and host_of(earlier_site) == host_of(best.url):
        p.website_status, reason = "confirmed", ""  # a person confirmed this site before
    return best, reason


def _site_line(p: Parastatal) -> str:
    """What the profiler is told about the home page discovery already found."""
    if not p.official_website:
        return ""
    if p.website_status == "confirmed":
        return (
            f"\nHome page already confirmed: {p.official_website}. "
            "Do not look for the website; leave candidate_websites empty."
        )
    return f"\nHome page proposed so far (not proved yet): {p.official_website}."


def build_parastatal_discovery(services: Services):
    def ulg(state: MasterState) -> dict:
        """The ULG category assesses the city government itself: one unit, the ULG.
        Nothing to discover; it is then profiled like a parastatal (Act, official website)."""
        run = state["run"]
        known = [p for p in state.get("known_parastatals") or [] if p.id == ULG_UNIT_ID]
        unit = (
            known[0]
            if known
            else Parastatal(
                id=ULG_UNIT_ID,
                name=run.ulg or f"{run.city_name} city government",
                type=ULG_TYPE,
                found_by="Your team",
                why_included="The city government is what this category assesses.",
            )
        )
        return {"parastatals": [unit]}

    def discover(state: MasterState) -> dict:
        run = state["run"]
        if services.settings.unit == "ulg":
            return ulg(state)
        known = list(state.get("known_parastatals") or [])
        if state.get("skip_research"):
            return {"parastatals": known}
        if building_on_earlier(state) and known:
            report(run.city_name, "Using the parastatals already in the Sources workbook")
            return {
                "parastatals": known,
                "issues": [
                    _team(
                        "info",
                        f"{run.city_name}: used the {len(known)} parastatal(s) already in the "
                        "Sources workbook; no new search for agencies. Choose 'Full refresh' "
                        "to search again.",
                        run.city_name,
                    )
                ],
            }
        listed = "\n".join(f"- {p.name} ({p.id})" for p in known) or "(none)"
        report(run.city_name, "Searching for the city's parastatals (usually a few minutes)")
        pages: list[tuple[str, str]] = []
        try:
            reply, urls, rejected = call_json(
                services,
                agent_for(services.settings, "discover"),
                f"City: {run.city_name}, {run.state_name}\nCity government (ULG): {run.ulg}\n\n"
                f"Already listed by the research team (include these, then find any others):\n"
                f"{listed}",
                DiscoverReply,
                scope=(scope := MemoryScope(city=run.city_name)),
                pages=pages,
                cache_dir=run_state.llm_dir(run),
            )
        except CallFailed as exc:
            return {
                "parastatals": known,
                "issues": [
                    _team(
                        "error",
                        f"Couldn't research the parastatals for {run.city_name}: {exc}. "
                        "Try again, or add them to the city register.",
                        run.city_name,
                    )
                ],
            }

        parastatals = list(known)
        added = []
        only = set(state.get("only_parastatals") or [])  # a clean test run: the register's agencies only
        left_out: list[str] = []
        offered: dict[str, list[str]] = {}  # agency id -> the home pages discovery offered for it
        for item in reply.parastatals:
            kind = canonical_type(item.type or "")
            if kind not in TYPE_CODES:  # unknown or missing: the common questions only
                kind = FALLBACK_TYPE
            evidence = [u for u in item.evidence_urls if u in urls]
            reason = item.why_included.strip()
            if item.status == "needs_review" and not reason.upper().startswith("NEEDS REVIEW"):
                reason = f"NEEDS REVIEW: {reason}".strip()  # the review screen looks for this
            candidate = Parastatal(
                id=_clean_id(item.id, item.name),
                name=item.name.strip(),
                type=kind,
                revenue_raising=bool(item.revenue_raising),
                capex_mandate=bool(item.capex_mandate),
                found_by="Agent",
                include=item.status == "eligible",
                why_included=reason,
                notes="Evidence: " + ", ".join(evidence)
                if evidence
                else "No supporting link was returned by a search; please check.",
            )
            match = next((p for p in parastatals if _same(p, candidate)), None)
            if match:  # the team already listed it: keep the team's details
                match.why_included = match.why_included or candidate.why_included
                offered[match.id] = [s.url for s in item.candidate_websites]
                continue
            if only and candidate.id not in only:  # the run was limited to named agencies: add no others
                left_out.append(candidate.name)
                continue
            while any(p.id == candidate.id for p in parastatals):
                candidate.id += "2"
            parastatals.append(candidate)
            added.append(candidate)
            offered[candidate.id] = [s.url for s in item.candidate_websites]

        to_research = [p for p in parastatals if p.include and (not only or p.id in only)]
        to_review = [p for p in parastatals if not p.include]
        issues = [
            Issue(phase="parastatal_checks", severity="info", ref=run.city_name, message=m)
            for m in rejected
        ] + memory_note(scope, run.city_name, "Parastatal discovery")
        # The agency's own home page, in the same step: each home page discovery offered is opened and
        # rated by our own check (no model). Agencies that already have a website keep it.
        official_so_far = [(u, t) for u, t in pages if is_official_host(u)]
        for p in to_research:
            if p.official_website or not offered.get(p.id):
                continue
            checks = check_candidates(
                services, run, p, offered[p.id], set(urls), official_so_far
            )
            best, reason = set_website(p, checks)
            if best is None and checks:
                issues.append(
                    _team(
                        "info",
                        f"{p.name}: discovery offered {checks[0].url} as the home page "
                        f"({checks[0].summary}). It is not proposed as official yet.",
                        p.id,
                    )
                )
            elif p.website_status == "proposed":
                issues.append(
                    _team(
                        "warning",
                        f"{p.name}: the website {best.url} is only proposed as the official "
                        f"website ({reason}). Nothing from it is used for answers until it is "
                        "confirmed here or in the Parastatals sheet.",
                        p.id,
                    )
                )
        if left_out:
            issues.append(
                _team(
                    "info",
                    f"{run.city_name}: this run is limited to the agencies listed in the city register; "
                    f"the search also found {', '.join(left_out)}, which were not added.",
                    run.city_name,
                )
            )
        names = ", ".join(f"{p.name} ({p.id})" for p in to_research) or "none"
        review = ", ".join(f"{p.name} ({p.id})" for p in to_review)
        issues.append(
            _team(
                "info",
                f"{run.city_name}: {len(to_research)} parastatal(s) to "
                f"assess ({len(added)} found by the agent): {names}."
                + (f" Not ticked (NEEDS REVIEW or left out): {review}." if review else ""),
                run.city_name,
            )
        )
        if not to_research:
            issues.append(
                _team(
                    "warning",
                    f"{run.city_name}: no parastatals will be researched. See 'notes from the "
                    "research' for what was found, tick any NEEDS REVIEW agencies on the review "
                    "screen, or add them to the city register.",
                    run.city_name,
                )
            )
        if reply.notes:
            issues.append(
                _team(
                    "info",
                    f"{run.city_name}, notes from the research: {reply.notes}",
                    run.city_name,
                )
            )
        report(
            run.city_name,
            f"Done: {len(to_research)} parastatal(s) to assess"
            + (f", {len(to_review)} not ticked" if to_review else ""),
        )
        official = [(u, t) for u, t in pages if is_official_host(u)]
        return {
            "parastatals": parastatals,
            "discovery_pages": official,
            "tool_urls": sorted(urls),
            "issues": issues,
        }

    def fan_out(state: MasterState):
        if state.get("skip_research") or not state.get("parastatals"):
            return "finish"
        only = set(state.get("only_parastatals") or [])
        todo = [p for p in state["parastatals"] if p.include and (not only or p.id in only)]
        if building_on_earlier(state):  # keep the website already confirmed for each agency
            todo = [p for p in todo if not p.official_website]
        # Parastatals the team excluded (Include? = No) are kept but not researched.
        return [
            Send(
                "profile_parastatal",
                {
                    "run": state["run"],
                    "parastatal": p,
                    "official_pages": state.get("discovery_pages", []),
                },
            )
            for p in todo
        ] or "finish"

    def profile_parastatal(task: ProfileTask) -> dict:
        p, run = task["parastatal"].model_copy(deep=True), task["run"]
        pages: list[tuple[str, str]] = []
        report(p.id, "Researching its Act, status and official website")
        try:
            reply, urls, rejected = call_json(
                services,
                agent_for(services.settings, "profile"),
                f"{services.settings.unit_label}: {p.name} ({p.id})\nCity: {run.city_name}, {run.state_name}\n"
                f"Type: {p.type}\nCity government (ULG): {run.ulg}" + _site_line(p),
                ProfileReply,
                scope=(scope := MemoryScope(city=run.city_name, parastatals=[p.id])),
                pages=pages,
                cache_dir=run_state.llm_dir(run),
            )
        except CallFailed as exc:
            return {
                "profiled": [p],
                "issues": [
                    _team(
                        "error",
                        f"{p.name}: couldn't research this parastatal ({exc}). Run Step 1 again.",
                        p.id,
                    )
                ],
            }

        p.governing_act = reply.governing_act or ""
        p.current_status = reply.current_status
        if p.found_by == "Agent":  # keep facts the team entered themselves
            if reply.has_chief_executive is not None:
                p.has_chief_executive = reply.has_chief_executive
            if reply.has_annual_budget is not None:
                p.has_annual_budget = reply.has_annual_budget
        official_pages = task.get("official_pages", []) + [
            (u, t) for u, t in pages if is_official_host(u)
        ]

        earlier_site, earlier_status = p.official_website, p.website_status
        # What discovery already found (its checks) stays in the running. A confirmed home page is
        # kept and not searched again; otherwise the new candidates are added to the old ones.
        checks = [c for c in [p.website_check, *p.other_websites] if c is not None]
        if earlier_status == "confirmed" and earlier_site and checks:
            pass  # confirmed already: kept as it is
        else:
            checks += check_candidates(
                services,
                run,
                p,
                reply.candidate_websites,
                urls,
                official_pages,
                skip_hosts={host_of(c.url) for c in checks},
            )
        best, status_reason = set_website(p, checks, earlier_site, earlier_status)

        issues = [
            Issue(phase="parastatal_checks", severity="info", ref=p.id, message=m) for m in rejected
        ] + memory_note(scope, p.id, "Website profiler")
        sources = []
        if best is None:
            top = (
                f" The best candidate was {checks[0].url} ({checks[0].summary})."
                if checks
                else " No candidate website was found."
            )
            issues.append(
                _team(
                    "warning",
                    f"{p.name}: no website could be confirmed as "
                    f"official.{top} Sources will still be researched.",
                    p.id,
                )
            )
        else:
            if p.website_status == "proposed":
                issues.append(
                    _team(
                        "warning",
                        f"{p.name}: the website {best.url} is only proposed as the official "
                        f"website ({status_reason}). Please confirm it: set 'Website Status' to "
                        f"confirmed in the Parastatals sheet. Score: {best.summary}",
                        p.id,
                    )
                )
            site, _ = vet_source(
                services,
                run,
                p,
                CandidateSource(
                    title=f"{p.name} — official website",
                    url=best.url,
                    source_type="Official website",
                    useful_for="Official information published by the parastatal",
                    home_page=True,
                ),
                provenance="website_check",  # from the register or our own check, not a search
                allowed_urls=urls | {best.url},  # our own check of the home page decides
            )
            if site:
                site.notes = f"Website check {best.summary}. {site.notes}"
                sources.append(site)
        if p.current_status and not p.current_status.lower().startswith("active"):
            issues.append(
                _team(
                    "warning",
                    f"{p.name}: may not be active under this name "
                    f'("{p.current_status}"). Please confirm.',
                    p.id,
                )
            )
        if reply.notes:
            p.notes = (p.notes + " " + reply.notes).strip()
        return {"profiled": [p], "sources": sources, "tool_urls": sorted(urls), "issues": issues}

    def finish(state: MasterState) -> dict:
        profiled = {p.id: p for p in state.get("profiled", [])}
        parastatals = [profiled.get(p.id, p) for p in state.get("parastatals", [])]
        matrix, issues = applicability_matrix(parastatals, selected_questions(state))
        return {"parastatals": parastatals, "applicability": matrix, "issues": issues}

    graph = StateGraph(MasterState, input_schema=DiscoveryInput)
    graph.add_node("discover", discover)
    graph.add_node("profile_parastatal", profile_parastatal)
    graph.add_node("finish", finish)
    graph.add_edge(START, "discover")
    graph.add_conditional_edges("discover", fan_out, ["profile_parastatal", "finish"])
    graph.add_edge("profile_parastatal", "finish")
    graph.add_edge("finish", END)
    return graph.compile(name="parastatal_discovery")
