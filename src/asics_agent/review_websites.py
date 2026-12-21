"""The website part of the review screen (app.py, review_panel), as plain functions.

Agencies whose website is only "proposed" (or that have none) are grouped under "Check these websites". Each
has the reason, a "Website is correct" tick box and an address box. What comes back for Step 1's
confirm_scope is `{agency id: {"website": address, "confirmed": bool}}` for the agencies a person changed
(see agents/website_review.py for what is done with it).
"""

NO_SITE = "No website was found."


def needs_check(p: dict) -> bool:
    """Proposed, or no website at all: a person should look. A confirmed website is shown ticked."""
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
    if not needs_check(p) and not (typed and typed.rstrip("/") != current.rstrip("/")):
        return None  # confirmed and the address is unchanged: nothing to save
    changed = bool(typed) and typed.rstrip("/") != current.rstrip("/")
    if not (ticked or changed):
        return None
    return {"website": typed or current, "confirmed": bool(ticked)}


# -- every agency is listed; the home page gets one free plain request ----------------------------------
OPENS_YES, OPENS_BROWSER, OPENS_NO = "yes", "needs browser", "no"
PROBE_SECONDS = 6.0  # short: the review screen must not wait
MIN_WORDS = 50  # fewer words in a 200 reply: an empty shell that only a browser can fill


def confirmed_line(p: dict) -> str:
    """The read-only line of an agency whose website is confirmed."""
    check = p.get("website_check") or {}
    if any("confirmed by a person" in str(r).lower() for r in check.get("reasons", [])):
        return "Confirmed by a person."
    page = check.get("name_proof_page") or check.get("url") or p.get("official_website") or ""
    return (
        f"Confirmed automatically, proof from page {page}." if page else "Confirmed automatically."
    )


def home_opens(url: str, client=None, seconds: float = PROBE_SECONDS) -> str:
    """ "yes" | "needs browser" | "no": ONE plain GET of the home page. No browser, no archive, no retry,
    no model, no paid call, no file saved. A 200 with real text is "yes"; a 200 with (almost) no text
    (a JavaScript page) or a refusal (401, 403, 429) is "needs browser"; anything else is "no"."""
    from asics_agent.links.accessibility import BROWSER_USER_AGENT, fetch, make_http_client
    from asics_agent.links.text import html_to_text

    if not (url or "").strip():
        return OPENS_NO
    own = client is None
    client = client or make_http_client(BROWSER_USER_AGENT, seconds)
    try:
        reply = fetch(client, url.strip(), seconds)
        code = reply.status_code
        if code in (401, 403, 429):
            return OPENS_BROWSER
        if code != 200:
            return OPENS_NO
        words = len(html_to_text(reply.content.decode("utf-8", errors="replace")).split())
        return OPENS_YES if words >= MIN_WORDS else OPENS_BROWSER
    except Exception:  # a refused connection, a timeout, a bad certificate: "no"
        return OPENS_NO
    finally:
        if own:
            client.close()


def opens_text(opens: str) -> str:
    return f"Home page opens: {opens}"


def crawl_warning(p: dict, opens: str | None) -> str:
    """A warning when the site crawl could not start for this agency, else ''."""
    site = (p.get("official_website") or "").strip()
    if not site:
        return "The site crawl cannot start: there is no website address."
    if p.get("website_status") != "confirmed":
        return "The site crawl will not start until this website is confirmed."
    if opens == OPENS_NO:
        return (
            "The site crawl may not start: the home page did not open with one plain request. "
            "Step 1 will also try the browser step; if that fails, open it by hand."
        )
    return ""
