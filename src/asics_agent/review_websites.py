"""The website part of the review screen (app.py, review_panel), as plain functions.

Agencies whose website is only "proposed" (or that have none) are grouped under "Check these websites". Each
has the reason, a "Website is correct" tick box and an address box. What comes back for Step 1's
confirm_scope is `{agency id: {"website": address, "confirmed": bool}}` for the agencies a person changed
(see agents/website_review.py for what is done with it).
"""

NO_SITE = "No website was found."


def needs_check(p: dict) -> bool:
    """Proposed, or no website at all: a person should look. A confirmed website is only shown."""
    return p.get("website_status") != "confirmed"


def reason(p: dict) -> str:
    """Why this website is only proposed, in one line."""
    if not p.get("official_website"):
        check = p.get("website_check")
        return (
            f"{NO_SITE} Best candidate: {check['url']} ({check['score']}/100)."
            if check and check.get("url")
            else NO_SITE
        )
    check = p.get("website_check") or {}
    why = (check.get("status_reason") or "").strip()
    score = f" Score {check['score']}/100 ({check['band']})." if check.get("band") else ""
    return (why[:1].upper() + why[1:] + "." if why and not why.endswith(".") else why) + score or (
        "Not proved yet."
    )


def choice(p: dict, typed: str, ticked: bool) -> dict | None:
    """The person's choice for one agency, or None when nothing changed."""
    current = (p.get("official_website") or "").strip()
    typed = (typed or "").strip()
    changed = bool(typed) and typed.rstrip("/") != current.rstrip("/")
    if not (ticked or changed):
        return None
    return {"website": typed or current, "confirmed": bool(ticked)}
