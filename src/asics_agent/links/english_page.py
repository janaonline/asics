"""English pages of the same website, for the agency-name proof (links/trust.py).

Many Karnataka sites open in Kannada at their plain address and keep the English name on `/en`. When the
name is not found on the home page, `english_pages_for` gives the pages to try, on the SAME host only:
  1. English pages of that host already saved in the shared cache (free);
  2. the site's own English link on the home page, then `/en` (one fetch each, only if still needed).
"""

import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from asics_agent.links.trust import TAGS, host_of

MAX_SAVED = 6
MAX_LINKS = 3
_ANCHOR = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)


def is_english_url(url: str) -> bool:
    path = urlsplit(url).path.rstrip("/").lower()
    return path.endswith("/en") or "lang=en" in url.lower()


def english_links(home_url: str, html: str) -> list[str]:
    """The site's own links to its English version: a link that says "English" or ends in /en."""
    found = []
    for m in _ANCHOR.finditer(html or ""):
        href, label = m.group(1).strip(), TAGS.sub(" ", m.group(2)).strip().lower()
        if href.startswith(("#", "javascript:", "mailto:")):
            continue
        url = urljoin(home_url, href)
        if host_of(url) != host_of(home_url):
            continue
        says_english = bool(re.search(r"\benglish\b", label)) and len(label) <= 20
        if says_english or label in {"en", "eng"} or (is_english_url(url) and len(label) <= 12):
            if url not in found and url.rstrip("/") != home_url.rstrip("/"):
                found.append(url)
    return found[:MAX_LINKS]


def saved_english_pages(cache_root: Path | None, host: str) -> list[tuple[str, str]]:
    """(url, html) of English pages of `host` the shared cache already holds."""
    out: list[tuple[str, str]] = []
    base = Path(cache_root) / "fetch" if cache_root else None
    if base is None or not base.is_dir():
        return out
    for meta_file in sorted(base.glob("*/meta.json")):
        try:
            meta = json.loads(meta_file.read_text())
        except (OSError, ValueError):
            continue
        url = meta.get("url", "")
        if host_of(url) != host or not is_english_url(meta.get("final_url") or url):
            continue
        snap = meta_file.parent / f"{meta.get('hash', '')}{meta.get('snapshot_ext', '')}"
        if snap.is_file():
            out.append((url, snap.read_text(encoding="utf-8", errors="ignore")))
        if len(out) >= MAX_SAVED:
            break
    return out


def english_pages_for(
    home_url: str,
    home_html: str,
    cache_root: Path | None,
    fetch: Callable[[str], str] | None = None,
) -> Callable[[], Iterable[tuple[str, str]]]:
    """A function for `rate_website(english_pages=...)`. It yields saved pages first, then fetches
    (through `fetch(url) -> html`, "" when it did not open) the site's English link and /en, one at a
    time, so the caller stops at the first page that proves the name."""
    host = host_of(home_url)

    def pages():
        yield from saved_english_pages(cache_root, host)
        if fetch is None:
            return
        parts = urlsplit(home_url)
        slash_en = f"{parts.scheme}://{parts.netloc}/en"
        for url in [*english_links(home_url, home_html), slash_en]:
            if host_of(url) == host and (html := fetch(url)):
                yield url, html

    return pages


def _html_of(access) -> str:
    path = getattr(access, "snapshot_path", None)
    if getattr(access, "verification_status", "") != "Verified" or not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def english_pages_for_run(url: str, access, services, run, *, fetch_allowed: bool = True):
    """`english_pages_for` wired to a run: the shared cache root and one plain page check per fetch."""
    from asics_agent.links.accessibility import check_url
    from asics_agent.links.fetch_chain import _cache_root

    def fetch(page_url: str) -> str:
        # One plain check: a name proof does not need the retries, browser or archive stages
        return _html_of(
            check_url(page_url, services.http, Path(run.cache_dir), services.settings.user_agent)
        )

    return english_pages_for(
        url,
        _html_of(access),
        _cache_root(services.settings),
        fetch if fetch_allowed else None,
    )
