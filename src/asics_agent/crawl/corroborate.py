"""Is a priority page type really missing from the site? The check a COMPLETE WITH GAPS crawl needs.

A crawl that read every topic page it found but did not find a priority page type (say, no RTI s.4 disclosures)
cannot say the page does not exist: its menu may have been drawn by script, or the page may sit off the menu.
For each missing type this module asks three more places, and the type is "corroborated" (really absent, as far
as these show) only when all three come back empty:

  1. the site's own list of pages: sitemap.xml and the Sitemap lines of robots.txt (already read as crawl seeds)
  2. the site's own search, where the home page has a search form (GET forms only; nothing is submitted by POST)
  3. one web search restricted to the agency's own domain, with the page type's terms. It needs a search tool,
     which a free crawl does not have: `web_search(domain, terms) -> [urls]` is passed in by the caller. When it
     is None the check is "pending" and the type stays uncorroborated.

A page any of these finds is queued as a crawl seed (and read when the crawl resumes), so a gap closes by being
filled, not by being waved through. Plain code; no model call.
"""

import re
from collections.abc import Callable
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from asics_agent.crawl import pages
from asics_agent.links.accessibility import _robots_allows

WebSearch = Callable[[str, str], list[str]]
_SEARCH_NAMES = (
    "s",
    "q",
    "query",
    "search",
    "keyword",
    "keywords",
    "searchtext",
    "term",
    "txtsearch",
)
_FORM = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.I | re.S)


def terms_for(code: str, rules: pages.Rules | None = None) -> str:
    """The words a person would search for to find this page type (its first listed phrase)."""
    rules = rules or pages.load_rules()
    t = next((t for t in rules.types if t.code == code), None)
    return (t.phrases[0] if t and t.phrases else (t.words[0] if t and t.words else code)).strip()


def search_form(html: str, base: str) -> tuple[str, str] | None:
    """(action address, field name) of a GET search form on the page, or None."""
    for attrs, body in _FORM.findall(html or ""):
        method = (re.search(r'method\s*=\s*["\']?(\w+)', attrs, re.I) or [None, "get"])[1].lower()
        if method != "get":
            continue
        for tag in re.findall(r"<input\b[^>]*>", body, re.I):
            name = (re.search(r'name\s*=\s*["\']([^"\']+)', tag, re.I) or [None, ""])[1]
            typ = (re.search(r'type\s*=\s*["\']([^"\']+)', tag, re.I) or [None, "text"])[1].lower()
            if name.lower() in _SEARCH_NAMES and typ in ("text", "search"):
                action = (re.search(r'action\s*=\s*["\']([^"\']*)', attrs, re.I) or [None, ""])[1]
                return urljoin(base, action or base), name
    return None


def own_search(
    client: httpx.Client, html: str, base: str, code: str, hosts, user_agent: str
) -> tuple[str, list[str]]:
    """("no search form" | "searched" | "not allowed" | "error", the addresses of pages of type `code` it listed)."""
    form = search_form(html, base)
    if form is None:
        return "no search form", []
    action, name = form
    url = f"{action}{'&' if '?' in action else '?'}{urlencode({name: terms_for(code)})}"
    try:
        if not _robots_allows(client, url, user_agent):
            return "not allowed", []
        r = client.get(url, follow_redirects=True, timeout=30)
    except httpx.HTTPError:
        return "error", []
    if r.status_code != 200:
        return "error", []
    links = pages.extract(r.text, str(r.url), frozenset(hosts))
    return "searched", [link.url for link in links if code in link.typed.types][:5]


def run(
    db,
    client: httpx.Client,
    home_html: str,
    home_url: str,
    hosts,
    missing: list[str],
    sitemap_urls: list[str],
    user_agent: str,
    web_search: WebSearch | None = None,
) -> dict[str, dict]:
    """{missing type: {"sitemap": [urls], "site_search": status, "site_search_found": [urls], "web_search":
    status, "web_search_found": [urls], "passed": bool}}. Pages found are queued in `db` as seeds."""
    rules = pages.load_rules()
    domain = urlsplit(home_url).netloc.lower().removeprefix("www.")
    typed_sitemap = {u: pages.classify("", u).types for u in sitemap_urls}
    out: dict[str, dict] = {}
    for code in missing:
        sm = [u for u, ty in typed_sitemap.items() if code in ty][:5]
        status, found = own_search(client, home_html, home_url, code, hosts, user_agent)
        web_status, web_found = "not run (no search tool in this run)", []
        if web_search is not None:
            try:
                web_found = [
                    u
                    for u in web_search(domain, terms_for(code, rules))
                    if pages.same_site(u, frozenset(hosts))
                ][:5]
                web_status = "searched"
            except Exception as exc:  # a failed search is "not run", never "found nothing"
                web_status = f"failed ({type(exc).__name__})"
        passed = web_status == "searched" and not (sm or found or web_found)
        out[code] = {
            "sitemap": sm,
            "site_search": status,
            "site_search_found": found,
            "web_search": web_status,
            "web_search_found": web_found,
            "passed": passed,
        }
        for u in (*sm, *found, *web_found):  # a page that was found is read, not ignored
            from asics_agent.links.fetch_chain import norm_key

            if not db.has(norm_key(u)):
                from asics_agent.crawl.state import Page

                db.add(
                    Page(
                        key=norm_key(u),
                        url=u,
                        host=urlsplit(u).netloc.lower().removeprefix("www."),
                        depth=1,
                        phase=0,
                        rel=3.0,
                        kind="doc" if pages.format_of(u) != "HTML" else "page",
                        link_types=code,
                        seed="corroboration",
                        seq=db.next_seq(),
                    )
                )
    return out


def lines(corroboration: dict[str, dict], rules: pages.Rules | None = None) -> list[str]:
    """Needs Attention text, one line per missing type."""
    rules = rules or pages.load_rules()
    out = []
    for code, c in corroboration.items():
        parts = [
            f"sitemap/robots.txt: {', '.join(c['sitemap']) if c['sitemap'] else 'no such page listed'}",
            f"site search: {c['site_search']}"
            + (f" ({', '.join(c['site_search_found'])})" if c["site_search_found"] else ""),
            f"site-restricted web search: {c['web_search']}"
            + (f" ({', '.join(c['web_search_found'])})" if c["web_search_found"] else ""),
        ]
        verdict = (
            "corroborated (no page found anywhere checked)" if c["passed"] else "NOT corroborated"
        )
        out.append(f"{rules.label(code)}: {verdict}; " + "; ".join(parts))
    return out
