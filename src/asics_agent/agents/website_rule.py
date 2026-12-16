"""Nothing from a website that is only "proposed" is used as it stands.

The agency's website is "confirmed" (name proof plus a government address or a government page that names
the agency, or a person ticked it) or only "proposed". For the sources that sit on a proposed website:

  * a NON-government host (not gov.in / nic.in): Use for Answers is forced to No, with the note
    "website not confirmed". The finder is not given its domain and the site crawl does not start from it.
  * a government host (gov.in / nic.in): Use for Answers stays as it is, the row gets the note
    "CONFIRM: website not confirmed, check it is the right agency.", and Step 2 and Step 3 cap the
    confidence of an answer that cites it at Medium (the same CONFIRM rule as an undated law).

A row a person verified keeps the person's decision. The rule is applied once, when Step 1 saves the Citation
Sheet, with the final website status, so a website a person confirms on the review screen frees its rows.
Plain code: no model, no network.
"""

from asics_agent.agents.common import is_official
from asics_agent.links.accessibility import site_of
from asics_agent.models import ALL_PARASTATALS, Issue, Parastatal, Source

NON_GOV_NOTE = "Use for Answers is No: website not confirmed."
GOV_NOTE = "CONFIRM: website not confirmed, check it is the right agency."
MARKERS = (NON_GOV_NOTE, GOV_NOTE)


def on_site(url: str, website: str) -> bool:
    """The address is on the website (or one of its sub-domains)."""
    site, host = site_of(website), site_of(url)
    return bool(site and host) and (host == site or host.endswith("." + site))


def is_proposed(parastatal: Parastatal) -> bool:
    return bool(parastatal.official_website) and parastatal.website_status == "proposed"


def needs_confirm(source: Source) -> bool:
    """A government-host row on a proposed website (Step 2 and Step 3 cap its answers at Medium)."""
    return GOV_NOTE in (source.notes or "")


def _strip(notes: str) -> str:
    for marker in MARKERS:
        notes = notes.replace(marker, "")
    return " ".join(notes.split())


def apply_website_rule(
    parastatals: list[Parastatal], sources: list[Source]
) -> tuple[list[Source], list[Issue], dict[str, int]]:
    """(sources, issues, counts). `counts` = {"forced_no": n, "confirm": n, "freed": n}."""
    by_id = {p.id: p for p in parastatals}
    counts = {"forced_no": 0, "confirm": 0, "freed": 0}
    out, per_agency = [], {}
    for s in sources:
        p = by_id.get(s.parastatal_id)
        if p is None or s.parastatal_id == ALL_PARASTATALS or s.human_verified:
            out.append(s)
            continue
        was_forced = NON_GOV_NOTE in (s.notes or "")
        base = _strip(s.notes or "")
        if is_proposed(p) and on_site(s.url, p.official_website):
            if is_official(s.url):
                s = s.model_copy(update={"notes": f"{GOV_NOTE} {base}".strip()})
                counts["confirm"] += 1
                per_agency.setdefault(p.id, [0, 0])[1] += 1
            else:
                if s.use_for_answers:
                    counts["forced_no"] += 1
                    per_agency.setdefault(p.id, [0, 0])[0] += 1
                s = s.model_copy(
                    update={"use_for_answers": False, "notes": f"{NON_GOV_NOTE} {base}".strip()}
                )
        elif was_forced or GOV_NOTE in (s.notes or ""):
            update = {"notes": base}
            if was_forced:  # the website is now confirmed: the row is offered for answers again
                update["use_for_answers"] = s.verification_status == "Verified"
                counts["freed"] += 1
            s = s.model_copy(update=update)
        out.append(s)
    issues = [
        Issue(
            phase="parastatal_checks",
            severity="warning",
            ref=pid,
            audience="team",
            message=(
                f"{by_id[pid].name}: its website {by_id[pid].official_website} is not confirmed. "
                f"{no} source row(s) on it are set to Use for Answers = No, and {gov} row(s) on a "
                "government address carry a CONFIRM note. Confirm the website to free them."
            ),
        )
        for pid, (no, gov) in per_agency.items()
    ]
    return out, issues, counts
