"""What a link or a page is: its type (from data/priority_pages.yaml), its format, its links, its dates.

Plain code, no network and no model. The keyword lists are data, so a new State's language or a new page
type is a change to the YAML file, not to this code.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urldefrag, urljoin, urlsplit

import yaml

from asics_agent.config import PROJECT_ROOT
from asics_agent.links.accessibility import site_of
from asics_agent.links.crawl import _Links
from asics_agent.links.fetch_chain import norm_key

RULES_PATH = PROJECT_ROOT / "data" / "priority_pages.yaml"
SHORT = 3  # a keyword this short must match a whole word ("rti", "pio", "act")


@dataclass(frozen=True)
class PageType:
    code: str
    label: str
    topic: bool
    priority: bool
    phrases: tuple[str, ...]
    words: tuple[str, ...]
    native: tuple[str, ...]
    exact: tuple[
        str, ...
    ] = ()  # a generic word that counts only when it is the whole link text, title or heading


@dataclass(frozen=True)
class Rules:
    types: tuple[PageType, ...]
    skip_text: tuple[str, ...]
    skip_params: frozenset[str]
    skip_ext: tuple[str, ...]
    readable: dict[str, tuple[str, ...]]  # format name -> extensions the fetch chain reads as text
    unread: dict[str, tuple[str, ...]]  # format name -> extensions nothing can read
    english_text: frozenset[str]
    english_segments: frozenset[str]

    @property
    def topic_codes(self) -> list[str]:
        return [t.code for t in self.types if t.topic]

    def label(self, code: str) -> str:
        return next((t.label for t in self.types if t.code == code), code)


@lru_cache(maxsize=4)
def load_rules(path: str | None = None) -> Rules:
    """The page types and skip lists. `path` is for tests; the default is data/priority_pages.yaml."""
    data = yaml.safe_load(Path(path or RULES_PATH).read_text(encoding="utf-8")) or {}
    lower = lambda xs: tuple(str(x).lower() for x in xs or [])  # noqa: E731
    types = tuple(
        PageType(
            code=code,
            label=str(spec.get("label") or code),
            topic=bool(spec.get("topic")),
            priority=bool(spec.get("priority")),
            phrases=lower(spec.get("phrases")),
            words=lower(spec.get("words")),
            native=lower(spec.get("native")),
            exact=lower(spec.get("exact")),
        )
        for code, spec in (data.get("types") or {}).items()
    )
    skip = data.get("skip") or {}
    alt = data.get("english_alternate") or {}
    return Rules(
        types=types,
        skip_text=lower(skip.get("text")),
        skip_params=frozenset(lower(skip.get("query_params"))),
        skip_ext=lower(skip.get("extensions")),
        readable={k: lower(v) for k, v in (data.get("readable_formats") or {}).items()},
        unread={k: lower(v) for k, v in (data.get("unread_formats") or {}).items()},
        english_text=frozenset(lower(alt.get("text"))),
        english_segments=frozenset(lower(alt.get("path_segments"))),
    )


def _norm(text: str) -> str:
    """Lower case, punctuation as single spaces: "Citizen's Charter" -> "citizen s charter" is avoided by
    dropping apostrophes first; "Bye-laws" -> "bye laws"."""
    text = (text or "").lower().replace("\u2019", "'").replace("'", "")
    return re.sub(r"[^\w()]+", " ", text).strip()


def _has(needle: str, haystack: str) -> bool:
    """`needle` as whole words in `haystack` (both already normalised)."""
    needle = _norm(needle)
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def non_latin(text: str) -> bool:
    """Mostly letters outside the Latin script (Devanagari, Kannada, Odia, Gujarati ...)."""
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(ord(c) > 0x024F for c in letters) / len(letters) > 0.5


_SCRIPT_NAMES = {"ORIYA": "odia", "LATIN": "english"}


def language_of(text: str) -> str:
    """A guess from the letters of a link text: the script most of them are in ("kannada", "devanagari", "odia",
    "english" for Latin letters), "" when there are no letters. A script is not a language, but it is what the
    page shows and it is free."""
    import unicodedata
    from collections import Counter

    count: Counter = Counter()
    for c in text or "":
        if c.isalpha():
            try:
                name = unicodedata.name(c).split()[0]
            except ValueError:
                continue
            count[name] += 1
    if not count:
        return ""
    name = count.most_common(1)[0][0]
    return _SCRIPT_NAMES.get(name, name.lower())


def slug_of(url: str) -> str:
    """The words in the address: its path and file name, \"-\", \"_\" and \".\" as spaces, a CamelCase name split."""
    path = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", urlsplit(url).path)
    return re.sub(r"[-_./+%]+", " ", path.lower()).strip()


STRONG = 2  # a type is assigned from this score up


@dataclass
class Typed:
    types: list[str] = field(default_factory=list)  # strongest first
    via: str = ""  # "text" | "slug" | "native": what recognised the strongest type
    non_english: bool = False
    scores: dict[str, int] = field(default_factory=dict)

    @property
    def topic(self) -> bool:
        topic = set(load_rules().topic_codes)
        return any(t in topic for t in self.types)


def classify(text: str = "", url: str = "", title: str = "", heading: str = "") -> Typed:
    """The page types of a link or a page. Evidence, strongest first: the words of the link text, the title and
    the first heading (a phrase scores 3, a single unambiguous word or a native-script word 2); then the
    address (a phrase scores 2; a single word in an address alone scores nothing). A type is assigned from 2.
    The page body is not used: every page of a site starts with the same menu."""
    rules = load_rules()
    out = Typed(non_english=non_latin(text or title or heading))
    visible = _norm(f"{text} {title} {heading}")
    raw = f"{text} {title} {heading}".lower()
    slug = _norm(slug_of(url))
    whole = {_norm(x) for x in (text, title, heading) if x}  # each of them as a whole
    best: dict[str, tuple[int, str]] = {}

    def note(code: str, score: int, via: str):
        if score > best.get(code, (0, ""))[0]:
            best[code] = (score, via)

    for t in rules.types:
        for ph in t.phrases:
            if _has(ph, visible):
                note(t.code, 3, "text")
            elif _has(ph, slug):
                note(t.code, 2, "slug")
        for w in t.words:
            if _has(w, visible):
                note(t.code, 2, "text")
        for n in t.native:
            if n in raw:
                note(t.code, 2, "native")
        for ex in t.exact:
            if ex in whole:
                note(t.code, 3, "text")
    out.scores = {c: s for c, (s, _) in best.items()}
    ranked = sorted((c for c, (s, _) in best.items() if s >= STRONG), key=lambda c: -best[c][0])
    out.types = ranked
    if ranked:
        out.via = best[ranked[0]][1]
    return out


def heading_of(html: str = "", text: str = "") -> str:
    """The first heading of a page (its first <h1>, else <h2>), or the first line of a document's text (after
    its "[page 1]" marker). "" when there is none. Used to type a page whose link text said nothing
    ("Download", "View", "Read more") or was in another script."""
    for tag in ("h1", "h2"):
        m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", html or "", re.I | re.S)
        if m and (h := re.sub(r"<[^>]+>|\s+", " ", m.group(1)).strip()):
            return h[:200]
    lines = [
        ln.strip()
        for ln in (text or "").splitlines()
        if ln.strip() and not ln.startswith(("SOURCE URL", "[page"))
    ]
    return " ".join(lines[:2])[:200] if text and "[page 1]" in text else ""


# -- format and kind of a URL or reply -------------------------------------------------------------------
def unread_format(url: str, rules: Rules | None = None) -> str:
    """ "Excel (old format)", "Word (old format)", "Presentation" or "Archive" for an address nothing can read
    as text, else "". Excel (.xlsx), CSV and Word (.docx) are read (links/office.py)."""
    rules = rules or load_rules()
    path = urlsplit(url).path.lower()
    for name, exts in rules.unread.items():
        if path.endswith(exts):
            return name
    return ""


def readable_office(url: str, rules: Rules | None = None) -> str:
    """ "Excel" or "Word" for an address the fetch chain reads as text (.xlsx, .csv, .docx), else ""."""
    rules = rules or load_rules()
    path = urlsplit(url).path.lower()
    for name, exts in rules.readable.items():
        if path.endswith(exts):
            return name
    return ""


def looks_like_pdf(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(".pdf")


def format_of(url: str, content_type: str = "", failure: str = "") -> str:
    """HTML, PDF, scanned PDF, Excel, Word or Presentation (the Site Pages "Format" column)."""
    if name := unread_format(url) or readable_office(url):
        return name
    pdf = looks_like_pdf(url) or "pdf" in (content_type or "")
    if pdf:
        return "scanned PDF" if failure == "scan" else "PDF"
    return "HTML"


# -- links -------------------------------------------------------------------------------------------------
@dataclass
class PageLink:
    url: str
    text: str
    in_menu: bool
    order: int
    typed: Typed
    english_alternate: bool = False
    # What a link decider may also use (filled by the crawler before it asks; empty when not known):
    depth: int = 0  # the depth the page behind this link would have (the home page is 0)
    title: str = ""  # the page's own title: only known once it is read, so empty for a link not yet opened
    language: str = ""  # script of the link text, lower case ("kannada", "devanagari"), "english" for Latin, "" none



class _Alternates(HTMLParser):
    """<link rel="alternate" hreflang="en" href=...> and <html lang>."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.english: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and "alternate" in (a.get("rel") or "").lower():
            if (a.get("hreflang") or "").lower().split("-")[0] == "en" and a.get("href"):
                self.english.append(a["href"])


def _allowed_host(host: str, hosts: frozenset[str]) -> bool:
    return host in hosts or any(host.endswith("." + h) for h in hosts)


def same_site(url: str, hosts: frozenset[str]) -> bool:
    return _allowed_host(site_of(url), hosts)


LANGUAGE_CODES = ("en", "kn")


def site_made_language_link(url: str, page_url: str) -> bool:
    """True for an address the SITE built wrongly out of its language switch or menu (seen on BWSSB: its English
    link is the current address with "en" glued on, so every English page links to a longer one, ...-en, ...-enen,
    ...-enenen, and its menu links end in the page's own slug plus "en"). The crawler joins links correctly; these
    addresses are broken in the site's own HTML. Two cases only, both for the codes in LANGUAGE_CODES:
      * the last segment ends in the code twice ("...-enen");
      * the last segment is the source page's last segment with the code glued on ("board" -> "boarden").
    A real ending "/en" (its own segment) and ordinary words ("children") are kept."""
    last = unquote(urlsplit(url).path).rstrip("/").rsplit("/", 1)[-1].lower()
    if not last or last in LANGUAGE_CODES:
        return False
    if any(last.endswith(c * 2) for c in LANGUAGE_CODES):
        return True
    here = [seg for seg in unquote(urlsplit(page_url).path).lower().rstrip("/").split("/") if seg]
    if here and here[-1] in LANGUAGE_CODES:
        here = here[:-1]
    return bool(here) and any(last == here[-1] + c for c in LANGUAGE_CODES)


_ROUTER = re.compile(r"""(?:routerlink|ng-reflect-router-link)\s*=\s*["']([^"']+)["']""", re.I)


def extract(
    html: str, page_url: str, hosts: frozenset[str], rules: Rules | None = None
) -> list[PageLink]:
    """Every link of a page that stays on the agency's site (its hosts and their sub-domains), in page
    order, typed, with the menu flag. Language and view switches, logins, social media, images and
    other files are dropped; documents (PDF, Excel, Word) are kept. An alternate-language link to the
    English version is kept and flagged."""
    rules = rules or load_rules()
    parser = _Links()
    alt = _Alternates()
    for p in (parser, alt):
        try:
            p.feed(html)
            p.close()
        except Exception:  # a broken page gives the links read so far
            pass
    seen, out = set(), []

    def add(href: str, text: str, menu: bool, english: bool = False):
        href = (href or "").strip()
        route = href[1:] if href.startswith("#/") and len(href) > 2 else ""
        if not href or (
            not route and href.startswith(("#", "mailto:", "tel:", "javascript:", "data:"))
        ):
            return
        # a single-page app's hash route ("#/services") is a page of its own: kept, on the page's own address
        url = (
            f"{urldefrag(page_url)[0]}#{route}" if route else urldefrag(urljoin(page_url, href))[0]
        )
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not same_site(url, hosts):
            return
        if site_made_language_link(url, page_url):
            return
        path = parts.path.lower()
        if path.endswith(rules.skip_ext):
            return
        if {k.lower() for k, _ in parse_qsl(parts.query)} & rules.skip_params:
            return
        low = text.lower()
        if not english and any(s in low for s in rules.skip_text):
            return
        key = norm_key(url)
        if key in seen or key == norm_key(page_url):
            return
        seen.add(key)
        out.append(
            PageLink(
                url=url,
                text=text[:160],
                in_menu=menu,
                order=len(out),
                typed=classify(text, url),
                english_alternate=english,
            )
        )

    for href, text, menu in parser.links:
        low = text.strip().lower()
        # a link whose text is just "English" (or "EN") goes to the English version of the page
        add(href, text, menu, low in rules.english_text)
    for href in alt.english:
        add(href, "English", False, True)
    # router links of a rendered single-page app (Angular routerLink, ng-reflect-router-link): a path "/x" is a
    # hash route "#/x" when the app's own anchors use hash routes, else a path of the site
    hashed = any(h.startswith("#/") for h, _, _ in parser.links)
    for m in _ROUTER.finditer(html or ""):
        r = m.group(1).strip()
        if r.startswith("/") and len(r) > 1:
            add(f"#{r}" if hashed else r, slug_of(r), True)
    return out


# -- pagers: "Next", numbered pages, "Load more" (found on the plain HTML; nothing is clicked) ----------------
_PAGE_URL = re.compile(
    r"[?&;](?:page|pageno|page_no|paged|pageindex|pagenumber|pagenum|pg)=\d+|/page/\d+", re.I
)
_PAGE_ONE = re.compile(
    r"(?:[?&;](?:page|pageno|page_no|paged|pageindex|pagenumber|pagenum|pg)=|/page/)0*1(?:\D|$)", re.I
)
_PAGER_CLASS = re.compile(r"pagina|pager|page-numbers|pagenav|page-nav|paging", re.I)
_CLIENT_CLASS = re.compile(r"datatables?_|paginate_button|dt-paging|dt-container|dataTables_wrapper", re.I)
_LOAD_CLASS = re.compile(r"load-?more|show-?more|view-?more|more-?results|infinite", re.I)
_LOAD_TEXT = re.compile(r"^(?:load|show|view|see)\s+more\b.{0,20}$|^more results$", re.I)
_ALL_TEXT = re.compile(r"^(?:view|show|see)\s+all\b.{0,20}$", re.I)
_NEXT_TEXT = re.compile(r"^(?:next(?:\s+page)?|older(?:\s+\w+)?|[»›>]+|\u2192)$", re.I)
_STEP_TEXT = re.compile(r"^(?:previous|prev|first|last|newer|[«‹<]+|\u2190)$", re.I)

NEXT, NUMBERED, LOAD_MORE, VIEW_ALL_JS, CLIENT_SIDE = (
    "next", "numbered", "load-more", "view-all-js", "client-side",
)  # fmt: skip


@dataclass
class Pagers:
    """What a page's HTML shows of pagination. `follow` are the same-site list pages it links to (never clicked
    controls); `kinds` what was seen; `open` is True when something was seen that the crawl cannot follow
    (a Load More or View all without an address, a pager with no link in it)."""

    kinds: list[str] = field(default_factory=list)
    follow: list[tuple[str, str]] = field(default_factory=list)  # (url, link text)
    open: bool = False

    @property
    def any(self) -> bool:
        return bool(self.kinds)


class _PagerParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool, bool, bool]] = []  # tag, pager, client, load
        self.items: list[dict] = []  # anchors and buttons
        self.link_next: list[str] = []
        self.cur: dict | None = None
        self.client = False  # a client-side (DataTables) pager is on the page
        self.pager_elements = 0

    def _flags(self, attrs) -> tuple[bool, bool, bool]:
        label = f"{attrs.get('class') or ''} {attrs.get('id') or ''}"
        client = bool(_CLIENT_CLASS.search(label))
        pager = bool(_PAGER_CLASS.search(label)) and not client
        return pager, client, bool(_LOAD_CLASS.search(label))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link":
            if "next" in (a.get("rel") or "").lower().split() and a.get("href"):
                self.link_next.append(a["href"])
            return
        if tag in VOID_TAGS:
            return
        pager, client, load = self._flags(a)
        self.stack.append((tag, pager, client, load))
        if pager:
            self.pager_elements += 1
        if client:
            self.client = True
        if tag in ("a", "button"):
            self.cur = {
                "tag": tag,
                "href": (a.get("href") or "").strip() if tag == "a" else "",
                "rel": (a.get("rel") or "").lower(),
                "in_pager": any(f[1] for f in self.stack),
                "in_client": any(f[2] for f in self.stack),
                "load_class": any(f[3] for f in self.stack),
                "text": "",
            }

    def handle_data(self, data):
        if self.cur is not None:
            self.cur["text"] += data

    def handle_endtag(self, tag):
        if tag in ("a", "button") and self.cur is not None and self.cur["tag"] == tag:
            self.cur["text"] = re.sub(r"\s+", " ", self.cur["text"]).strip()
            self.items.append(self.cur)
            self.cur = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


VOID_TAGS = {"br", "img", "input", "meta", "hr", "area", "base", "col", "embed", "source", "wbr"}


def _usable(href: str) -> bool:
    """An address a plain request can open: not empty, "#", "javascript:" or a page-internal anchor."""
    h = (href or "").strip().lower()
    return bool(h) and not h.startswith(("javascript:", "mailto:", "tel:", "data:")) and (
        not h.startswith("#") or h.startswith("#/")
    )


def find_pagers(
    html: str, page_url: str, hosts: frozenset[str], rules: Rules | None = None
) -> Pagers:
    """The pagination a page's plain HTML shows: rel=next (link or anchor), numbered links and Next in a pager
    element, links whose address has ?page=N, /page/N or PageIndex=N, "Load more" and "View all" controls that
    have no address, and a client-side table pager (DataTables), which is recognised and ignored because the
    rows are already in the page. A carousel's Next/Previous, a phone number and a plain "View more" link to
    another page are not pagers."""
    rules = rules or load_rules()
    parser = _PagerParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    out = Pagers()
    kinds: set[str] = set()
    seen: set[str] = set()
    here = norm_key(page_url)

    def follow(href: str, text: str) -> bool:
        url = urldefrag(urljoin(page_url, href))[0] if not href.startswith("#/") else None
        if url is None or not same_site(url, hosts):
            return False
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.path.lower().endswith(rules.skip_ext):
            return False
        if site_made_language_link(url, page_url):
            return False
        if {k.lower() for k, _ in parse_qsl(parts.query)} & rules.skip_params:
            return False
        key = norm_key(url)
        if key != here and key not in seen:
            seen.add(key)
            out.follow.append((url, text[:60]))
        return True

    for href in parser.link_next:
        if follow(href, "next"):
            kinds.add(NEXT)
    unusable_pager = False
    for it in parser.items:
        text, href, in_pager = it["text"], it["href"], it["in_pager"]
        usable = it["tag"] == "a" and _usable(href)
        if it["in_client"]:
            continue
        is_next = "next" in it["rel"].split() or bool(_NEXT_TEXT.match(text))
        is_num = text.isdigit() and len(text) <= 4
        page_like = bool(_PAGE_URL.search(href))
        if usable and is_num and text == "1" and _PAGE_ONE.search(href):
            kinds.add(NUMBERED)  # the link to the list's first page ("1"): the page being read or the root
            continue
        if usable and (
            "next" in it["rel"].split()
            or (in_pager and (is_next or is_num or bool(_STEP_TEXT.match(text)) or page_like))
            or (page_like and (is_next or is_num or bool(_STEP_TEXT.match(text))))
        ):
            if follow(href, text or "page"):
                kinds.add(NEXT if is_next else NUMBERED)
            continue
        if not usable and in_pager and (is_next or is_num):
            kinds.add(NEXT if is_next else NUMBERED)
            unusable_pager = True
            continue
        if not usable and (_LOAD_TEXT.match(text) or it["load_class"] and not text.isdigit() and text):
            kinds.add(LOAD_MORE)
            out.open = True
        elif not usable and _ALL_TEXT.match(text):
            kinds.add(VIEW_ALL_JS)
            out.open = True
    if unusable_pager and not out.follow:
        out.open = True  # a pager with no link in it (script-driven): nothing here can follow it
    if parser.client:
        kinds.add(CLIENT_SIDE)
    order = [NEXT, NUMBERED, LOAD_MORE, VIEW_ALL_JS, CLIENT_SIDE]
    out.kinds = [k for k in order if k in kinds]
    return out


# -- dates -------------------------------------------------------------------------------------------------
_PERIOD = re.compile(
    r"\b(?:fy|f\.y\.|financial year|year|annual report|budget|accounts)?\s*"
    r"((?:19|20)\d{2})\s*[-–/]\s*((?:19|20)?\d{2,4})\b",
    re.I,
)


def period_covered(text: str) -> str:
    """ "2023-24" style period named in the title or the start of the text ("" when none)."""
    m = _PERIOD.search(text[:1500])
    if not m:
        return ""
    a, b = m.group(1), m.group(2)
    b = b[-2:] if len(b) == 4 else b
    try:
        if int(b) != (int(a[-2:]) + 1) % 100:
            return ""
    except ValueError:
        return ""
    return f"{a}-{b}"


# -- the main content of a page (menus and navigation removed) -------------------------------------------
_DROP = {"script", "style", "nav", "header", "footer", "aside", "noscript", "form", "select", "svg"}
_NAVISH = re.compile(
    r"(?:^|[-_ ])(nav|navbar|menu|sidebar|breadcrumb|footer|header|skip|topbar)(?:$|[-_ ])", re.I
)


class _Main(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth_skip: list[str] = []
        self.text: list[str] = []
        self.main: list[str] = []
        self._in_main = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.depth_skip:
            if tag not in ("br", "img", "input", "meta", "link", "hr"):
                self.depth_skip.append(tag)
            return
        label = f"{a.get('class') or ''} {a.get('id') or ''} {a.get('role') or ''}"
        if (
            tag in _DROP
            or _NAVISH.search(label)
            or (a.get("role") or "") in ("navigation", "banner")
        ):
            self.depth_skip.append(tag)
            return
        if tag in ("main", "article") or (a.get("role") or "") == "main":
            self._in_main += 1

    def handle_endtag(self, tag):
        if self.depth_skip:
            self.depth_skip.pop()
        elif tag in ("main", "article") and self._in_main:
            self._in_main -= 1

    def handle_data(self, data):
        if self.depth_skip or not data.strip():
            return
        self.text.append(data.strip())
        if self._in_main:
            self.main.append(data.strip())


def main_text(html: str, limit: int = 600) -> str:
    """The page's own content: scripts, <nav>, <header>, <footer>, <aside>, forms and anything whose class or id
    says menu, navbar, sidebar, breadcrumb or footer are dropped; the text of <main> or <article> is used
    when the page has one. First `limit` characters, whitespace collapsed."""
    parser = _Main()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    words = parser.main or parser.text
    return re.sub(r"\s+", " ", " ".join(words)).strip()[:limit]
