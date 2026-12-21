"""Website trust check: is a candidate website really the parastatal's official site?

Every signal is checked in code and explained in plain language, so the research team can
see *why* a website was trusted. Points (capped at 100):

  Government domain (.gov.in / .nic.in)                         +40
  Linked from other official government websites ("backlinks") +20 (one site) / +30 (two+)
  Says it is run by the government / hosted by NIC               +10
  Lists a government email address (…@….gov.in / nic.in)         +10
  Opens properly and shows real content                          +10
  Has Right to Information (RTI) / PIO details                   +5
  Its social media accounts are also linked from a government page  +5
  Name or short name appears in the web address or page title    +5

A known non-official site (Wikipedia, directories, social media, blog hosts) scores 0. A
website that doesn't open scores at most 49, but a gov.in / nic.in address carrying the
parastatal's own name is still rated "Probably official", for a person to confirm.

Bands: 70+ "Official", 50-69 "Probably official" (used, but the team should confirm),
below 50 "Not confirmed" (not used as the official website).

Status (Stage 2b): a score alone does not prove the site is THIS agency's (every karnataka.gov.in
site reaches 70). A website is "confirmed" only when all three hold, and "proposed" (a person
should confirm) otherwise:
  1. the score is 70 or more;
  2. name proof: the agency's name, an alias or its short name is in the page title, a heading or the
     footer or its "Content Owned and maintained by:" line (a government email address does not count;
     Bangalore and Bengaluru are the same, see data/place_name_aliases.yaml). When the home page is in
     another language the site's own English pages (same host only) are tried too, and the reasons
     say which page gave the proof;
  3. a government address (gov.in / nic.in), or a fetched gov.in / nic.in page that names the agency
     next to a link to the site.
A site on another domain with no such government page is never confirmed. Two different sites that
both pass leave the choice to a person.
"""

import re
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from asics_agent.models import AccessCheck, WebsiteCheck

OFFICIAL_SUFFIXES = (".gov.in", ".nic.in")
NOT_OFFICIAL_HOSTS = {
    "wikipedia.org": "an encyclopedia",
    "justdial.com": "a business directory",
    "indiamart.com": "a business directory",
    "facebook.com": "a social media page",
    "twitter.com": "a social media page",
    "x.com": "a social media page",
    "instagram.com": "a social media page",
    "linkedin.com": "a social media page",
    "youtube.com": "a video site",
    "blogspot.com": "a blog",
    "wordpress.com": "a blog",
    "medium.com": "a blog",
    "sites.google.com": "a free website builder",
}
SOCIAL = re.compile(
    r"https?://(?:www\.)?(?:twitter\.com|x\.com|facebook\.com|instagram\.com|youtube\.com)"
    r"/(?:@)?([A-Za-z0-9_.\-]{3,})",
    re.I,
)
GOV_EMAIL = re.compile(r"[\w.+\-]+@(?:[\w\-]+\.)*(?:gov\.in|nic\.in)\b", re.I)
OWNERSHIP = re.compile(
    r"government of [a-z ]+|govt\.? of [a-z ]+|national informatics cent(?:re|er)|"
    r"(?:hosted|designed|developed|maintained) by nic\b|official website of",
    re.I,
)
RTI = re.compile(r"right to information|\bRTI\b|public information officer", re.I)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)

OFFICIAL, PROBABLY = 70, 50
GENERIC_NAME_WORDS = {"the", "of", "and", "limited", "ltd", "pvt", "private"}
ALIASES_FILE = Path(__file__).resolve().parents[3] / "data" / "place_name_aliases.yaml"
# Used only if the data file is missing, so the name check still knows the old pairs.
_DEFAULT_SPELLINGS = {"bengaluru": "bangalore", "bombay": "mumbai", "bhubaneshwar": "bhubaneswar"}


@lru_cache(maxsize=1)
def load_spellings(path: Path = ALIASES_FILE) -> dict[str, str]:
    """other spelling -> the spelling we use (data/place_name_aliases.yaml)."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        pairs = {str(k).lower(): str(v).lower() for k, v in (data.get("spellings") or {}).items()}
    except (OSError, yaml.YAMLError, AttributeError):
        pairs = {}
    return pairs or dict(_DEFAULT_SPELLINGS)


OWNER_LINE = re.compile(
    r"(?:content\s+)?owned\s+(?:and|&)\s+maintained\s+by\s*:?\s*(.{0,200})", re.I | re.S
)
H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
FOOTER = re.compile(r"<footer[^>]*>(.*?)</footer>", re.I | re.S)
TAGS = re.compile(r"<[^>]+>")
BACKLINK_WINDOW = 300  # characters either side of the link in which the agency must be named


def host_of(url: str) -> str:
    host = urlsplit(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def is_official_host(url: str) -> bool:
    return host_of(url).endswith(OFFICIAL_SUFFIXES)


def _words(text: str) -> list[str]:
    """Lower-case words, one spelling for the same place (Bengaluru = Bangalore)."""
    spellings = load_spellings()
    return [spellings.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower())]


FORMERLY = re.compile(r"^(?:formerly|earlier|previously|now|also|known as|called)\s+", re.I)


def _name_forms(name: str, aliases=()) -> tuple[list[list[str]], list[str]]:
    """(full-name forms, short names). A bracket in a name, "X (formerly Y)" or "X (CRUT)", gives
    Y as another name, or a short name when it is one word."""
    forms, shorts = [], []
    for text in (name, *aliases):
        main = re.sub(r"\([^)]*\)", " ", text)
        for inner in re.findall(r"\(([^)]*)\)", text):
            inner = FORMERLY.sub("", inner.strip())
            (forms if len(_words(inner)) >= 2 else shorts).append(inner)
        forms.append(main)
    cleaned = [[w for w in _words(f) if w not in GENERIC_NAME_WORDS] for f in forms]
    return [f for f in cleaned if len(f) >= 2], [
        w for x in shorts for w in _words(x) if len(w) >= 3
    ]


def names_agency(
    text: str, name: str, short_id: str, aliases=(), city: str = "", host: str = ""
) -> bool:
    """Is the agency named in `text`? Its full name (or an alias) with every word present, or its short
    name as a whole word. A short name alone (e.g. "BDA") is not enough on a page that does not say which
    city, unless the web address carries it too: two cities have a BDA."""
    have = set(_words(text))
    forms, shorts = _name_forms(name, aliases)
    if any(all(w in have for w in form) for form in forms):
        return True
    city_words = _words(city)
    for short in {short_id.lower(), *shorts}:
        if len(short) >= 3 and short in have:
            if short in host or not city_words or all(w in have for w in city_words):
                return True
    return False


def _proof_text(html: str, text: str) -> str:
    """Where a site names itself: the page title, its headings and its footer."""
    if not html:
        return text[:2000]
    parts = [m.group(1) for m in TITLE.finditer(html)][:1]
    parts += [m.group(1) for m in H1.finditer(html)][:3]
    parts += [m.group(1)[:3000] for m in FOOTER.finditer(html)][:2]
    plain = TAGS.sub(" ", " ".join(parts))
    # "Content Owned and maintained by: <agency>" often sits in a plain block, not in a <footer> tag
    owner = OWNER_LINE.search(TAGS.sub(" ", html))
    return plain + (" " + owner.group(1) if owner else "")


def _named_backlink(host: str, official_pages, name, short_id, aliases, city) -> bool:
    """A fetched gov.in / nic.in page that names the agency within a few hundred characters of the site's address."""
    for page_url, page_text in official_pages:
        if not is_official_host(page_url) or host_of(page_url) == host:
            continue
        lower = page_text.lower()
        start = lower.find(host)
        while start != -1:
            window = page_text[
                max(0, start - BACKLINK_WINDOW) : start + len(host) + BACKLINK_WINDOW
            ]
            window = window.replace(host, " ")  # the address itself must not count as the name
            if names_agency(window, name, short_id, aliases, city):
                return True
            start = lower.find(host, start + len(host))
    return False


def _not_official(host: str) -> str | None:
    return next(
        (kind for h, kind in NOT_OFFICIAL_HOSTS.items() if host == h or host.endswith("." + h)),
        None,
    )


def _deobfuscate(text: str) -> str:
    """Indian government sites often write emails as name[at]dept[dot]gov[dot]in."""
    return re.sub(
        r"\s*[\[\(]\s*dot\s*[\]\)]\s*",
        ".",
        re.sub(r"\s*[\[\(]\s*at\s*[\]\)]\s*", "@", text, flags=re.I),
        flags=re.I,
    )


def _read(path: str | None) -> str:
    if not path or not Path(path).exists():
        return ""
    return Path(path).read_text(encoding="utf-8", errors="ignore")


def rate_website(
    url: str,
    check: AccessCheck,
    parastatal_id: str,
    parastatal_name: str,
    official_pages: list[tuple[str, str]],
    *,
    aliases=(),
    city: str = "",
    english_pages: "Callable[[], Iterable[tuple[str, str]]] | None" = None,
) -> WebsiteCheck:
    """Score one candidate. `official_pages` are (url, text) of pages fetched during
    research; only those on government domains count as backlinks. `aliases` (other names of
    the agency) and `city` help the name proof."""
    host = host_of(url)
    result = WebsiteCheck(url=url, opens=check.verification_status == "Verified")
    reasons = result.reasons

    if kind := _not_official(host):
        reasons.append(f"This is {kind}, not an official website (0)")
        return result

    score = 0
    if host.endswith(OFFICIAL_SUFFIXES):
        score += 40
        reasons.append("Government web address (gov.in / nic.in) (+40)")

    linking = sorted(
        {
            host_of(page_url)
            for page_url, text in official_pages
            if is_official_host(page_url) and host_of(page_url) != host and host in text.lower()
        }
    )
    if linking:
        points = 30 if len(linking) > 1 else 20
        score += points
        reasons.append(
            f"Linked from {len(linking)} other government website(s): "
            f"{', '.join(linking[:4])} (+{points})"
        )
    else:
        reasons.append("No other government website seen linking to it (0)")

    html = _read(check.snapshot_path)
    text = _deobfuscate(_read(check.content_path) or html)
    if result.opens:
        score += 10
        reasons.append("Opens properly and shows real content (+10)")
    else:
        reasons.append(
            "Did not open properly in the automatic check: "
            + (" ".join(check.reasons) or "unknown reason")
        )

    if text:
        if OWNERSHIP.search(text):
            score += 10
            reasons.append("Says it is run by the government or hosted by NIC (+10)")
        if email := GOV_EMAIL.search(text):
            score += 10
            reasons.append(f"Lists a government email address ({email.group(0)}) (+10)")
        if RTI.search(text):
            score += 5
            reasons.append("Has Right to Information (RTI) details (+5)")

        handles = {m.group(1).lower() for m in SOCIAL.finditer(html or text)}
        shared = sorted(
            h
            for h in handles
            if any(is_official_host(u) and h in t.lower() for u, t in official_pages)
        )
        if shared:
            score += 5
            reasons.append(
                f"Its social media account ({shared[0]}) is also linked from a government page (+5)"
            )

    title = TITLE.search(html)
    title_text = title.group(1).lower() if title else ""
    words = [
        w
        for w in re.findall(r"[a-z]{4,}", parastatal_name.lower())
        if w not in {"board", "authority", "corporation", "limited", "development"}
    ]
    name_matches = parastatal_id.lower() in host or (
        title_text
        and (parastatal_id.lower() in title_text or sum(w in title_text for w in words) >= 2)
    )
    if name_matches:
        score += 5
        reasons.append("Its name or short name is in the web address or page title (+5)")

    score = min(score, 100)
    if not result.opens:
        score = min(score, PROBABLY - 1)  # a site that doesn't open can't be confirmed
    result.name_proof = result.opens and names_agency(
        _proof_text(html, text), parastatal_name, parastatal_id, aliases, city, host
    )
    if result.name_proof:
        result.name_proof_page = url
    elif result.opens and english_pages is not None:
        # The home page may be in another language: try this site's own English pages (same host only)
        for page_url, page_html in english_pages():
            if host_of(page_url) != host or not page_html:
                continue
            if names_agency(
                _proof_text(page_html, ""), parastatal_name, parastatal_id, aliases, city, host
            ):
                result.name_proof, result.name_proof_page = True, page_url
                break
    if result.name_proof:
        where = "the home page" if result.name_proof_page == url else result.name_proof_page
        reasons.append(
            f"Name proof: the agency's name is in the title, a heading, the footer or the "
            f"'Content Owned and maintained by' line of {where}"
        )
    result.named_backlink = _named_backlink(
        host, official_pages, parastatal_name, parastatal_id, aliases, city
    )
    result.score = score
    result.band = (
        "Official"
        if score >= OFFICIAL
        else "Probably official"
        if score >= PROBABLY
        else "Not confirmed"
    )
    if not result.opens and host.endswith(OFFICIAL_SUFFIXES) and name_matches:
        # Many genuine government sites are slow or need JavaScript, so the automatic check
        # can't open them. A government address carrying the parastatal's own name is still
        # strong evidence; a person confirms it by opening the link.
        result.band = "Probably official"
        reasons.append(
            "Government web address with its own name, but the automatic check "
            "couldn't open it: please open it in your browser to confirm"
        )
    set_status(result)
    return result


def set_status(result: WebsiteCheck) -> WebsiteCheck:
    """Fill `status` and `status_reason` (see the module note), and say so in the reasons."""
    host = host_of(result.url)
    gov = host.endswith(OFFICIAL_SUFFIXES)
    why = []
    if _not_official(host):
        why.append("a directory, encyclopedia or social media page is never the official website")
    else:
        if result.score < OFFICIAL:
            why.append(f"the score is {result.score}, below {OFFICIAL}")
        if not result.name_proof:
            why.append(
                "the agency's name is not in the page title, a heading or the footer"
                if result.opens
                else "the page did not open, so its name could not be checked"
            )
        if not gov and not result.named_backlink:
            why.append(
                "it is not on a gov.in / nic.in address and no government page that names "
                "the agency links to it"
            )
    result.status = "proposed" if why else "confirmed"
    result.status_reason = "; ".join(why)
    result.reasons[:] = [r for r in result.reasons if not r.startswith("Website status: ")]
    result.reasons.append(
        "Website status: confirmed (the agency's name is on the page and the address is "
        "government or linked from a government page that names it)"
        if not why
        else f"Website status: proposed, a person should confirm: {result.status_reason}"
    )
    return result


def website_status(best: WebsiteCheck | None, checks: list[WebsiteCheck]) -> tuple[str, str]:
    """(status, reason) of the website chosen as official. "" when there is none. Two different
    sites that both pass the check are left to a person."""
    if best is None:
        return "", ""
    others = [
        c
        for c in checks
        if c is not best and c.status == "confirmed" and host_of(c.url) != host_of(best.url)
    ]
    if best.status == "confirmed" and others:
        return (
            "proposed",
            f"{others[0].url} also passes the check: a person should choose between them",
        )
    return best.status, best.status_reason


def best_official(checks: list[WebsiteCheck]) -> WebsiteCheck | None:
    usable = [c for c in checks if c.band != "Not confirmed"]
    return max(usable, key=lambda c: c.score) if usable else None
