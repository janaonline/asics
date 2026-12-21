"""A person's website choices at the review screen (confirm_scope).

For each agency the screen has a "Website is correct" tick box and an address box. The choice comes back as
`{agency id: {"website": address, "confirmed": true/false}}`:

  * ticked, same address     -> status "confirmed" (a person's tick is the proof; no network).
  * a new address            -> checked by our own code (no model). If it opens: ticked = "confirmed",
                                not ticked = whatever the website rules say (usually "proposed"). If it does
                                not open, or is not a web address: kept "proposed" (a bad address is ignored)
                                and a message says so. The earlier site stays under "Other Websites Checked".
  * not ticked, same address -> nothing changes.

Each person's confirmation is written to the Technical Log ("website confirmed by a person"), and the
status is saved to the Parastatals sheet (Official Website, Website Status), which the next run keeps.
"""

from pathlib import Path
from urllib.parse import urlparse

from asics_agent.links.english_page import english_pages_for_run
from asics_agent.links.fetch_chain import check_url_staged
from asics_agent.links.trust import rate_website, website_status
from asics_agent.models import Issue, Parastatal, RunContext
from asics_agent.progress import report
from asics_agent.services import Services

BY_PERSON = "Confirmed by a person on the review screen"


def valid_address(text: str) -> str:
    """The address cleaned up, or "" when it is not a web address."""
    url = (text or "").strip()
    if url and "://" not in url and " " not in url:
        url = "https://" + url
    try:
        parts = urlparse(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or " " in url:
        return ""
    host = parts.hostname or ""
    return url if "." in host and not host.startswith(".") and not host.endswith(".") else ""


def _same(a: str, b: str) -> bool:
    key = lambda u: (urlparse(u).netloc.lower().removeprefix("www."), urlparse(u).path.strip("/"))  # noqa: E731
    return bool(a and b) and key(a) == key(b)


def _info(p: Parastatal, severity: str, message: str) -> Issue:
    return Issue(
        phase="parastatal_checks", severity=severity, audience="team", ref=p.id, message=message
    )


def apply_website_choices(
    services: Services, run: RunContext, parastatals: list[Parastatal], choices: dict
) -> tuple[list[Parastatal], list[Issue]]:
    """(parastatals, issues): the person's tick boxes and corrected addresses applied."""
    issues: list[Issue] = []
    result = []
    for p in parastatals:
        choice = choices.get(p.id) if isinstance(choices, dict) else None
        if not isinstance(choice, dict):
            result.append(p)
            continue
        p = p.model_copy(deep=True)
        typed = str(choice.get("website") or "").strip()
        ticked = bool(choice.get("confirmed"))
        url = valid_address(typed) if typed else ""
        if typed and not url:
            issues.append(
                _info(
                    p,
                    "warning",
                    f"{p.name}: '{typed}' is not a web address, so the website was left as it was "
                    f"({p.official_website or 'none'}).",
                )
            )
            typed = ""
        if url and not _same(url, p.official_website):
            earlier = p.website_check
            report(p.id, f"Checking the website a person typed: {url}")
            try:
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
                    [],
                    aliases=p.aliases,
                    city=run.city_name,
                    english_pages=english_pages_for_run(url, access, services, run),
                )
            except Exception as exc:  # the run must not stop for a bad address
                check, access = None, None
                issues.append(_info(p, "warning", f"{p.name}: could not check {url} ({exc})."))
            if earlier is not None:
                p.other_websites = [earlier, *p.other_websites]
            if check is None or not check.opens:
                p.official_website = url
                p.website_check = check
                p.website_status = "proposed"
                issues.append(
                    _info(
                        p,
                        "warning",
                        f"{p.name}: {url} could not be opened by our check, so it is kept as "
                        "proposed even if ticked. Check the address, or confirm it in the "
                        "Parastatals sheet.",
                    )
                )
                result.append(p)
                continue
            p.official_website, p.website_check = url, check
            p.website_status = website_status(check, [check])[0]
        if ticked and p.official_website:
            p.website_status = "confirmed"
            if p.website_check is not None:
                p.website_check.status, p.website_check.status_reason = "confirmed", ""
                if BY_PERSON not in p.website_check.reasons:
                    p.website_check.reasons.append(BY_PERSON)
            issues.append(
                _info(p, "info", f"{p.name}: website confirmed by a person: {p.official_website}")
            )
        result.append(p)
    return result, issues
