"""Where a crawl starts besides the home page's links: the site's own list of pages, and what people already cited.

  sitemap.xml and the Sitemap lines of robots.txt   the agency's own list of its pages (a sitemap index is followed
                                                    one level; a compressed sitemap is not read)
  Citation Sheet rows                               every URL already in the agency's Citation Sheet on one of the
                                                    agency's own hosts, human-verified rows included

A seed is a candidate, not a finding: it goes in the queue like a link (typed from its address, read by the same
fetch chain, robots.txt and caps) and the crawl records how it was found. Plain code; the only network call is the
GET of sitemap.xml / robots.txt, which obey robots.txt and the host politeness of the crawler.
"""

import gzip
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from asics_agent.links.accessibility import _robots_allows, site_of

MAX_SITEMAP_URLS = 3000
MAX_SITEMAPS = 6


@dataclass(frozen=True)
class Seed:
    url: str
    how: str  # "sitemap" | "robots" | "citation sheet" | "menu" (a page the menu crawl opened)


def _loc(xml: str) -> list[str]:
    return [u.strip() for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml or "", re.I)]


def robots_sitemaps(client: httpx.Client, home: str, user_agent: str) -> list[str]:
    """The Sitemap: lines of the host's robots.txt."""
    base = f"{urlsplit(home).scheme}://{urlsplit(home).netloc}"
    try:
        r = client.get(f"{base}/robots.txt", follow_redirects=True, timeout=20)
    except httpx.HTTPError:
        return []
    if r.status_code != 200:
        return []
    return [
        m.strip()
        for m in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text)
        if m.strip().lower().startswith("http")
    ]


def sitemap_seeds(
    client: httpx.Client,
    home: str,
    user_agent: str,
    *,
    max_urls: int = MAX_SITEMAP_URLS,
    max_files: int = MAX_SITEMAPS,
    read_gz: bool = False,
) -> list[Seed]:
    """Pages listed by /sitemap.xml and by the Sitemap lines of robots.txt (index files followed one level).
    The two caps and `read_gz` (compressed .xml.gz sitemaps) are for the link map, which lifts them."""
    base = f"{urlsplit(home).scheme}://{urlsplit(home).netloc}"
    found = [(u, "robots") for u in robots_sitemaps(client, home, user_agent)]
    default = f"{base}/sitemap.xml"
    if default not in [u for u, _ in found]:
        found.append((default, "sitemap"))
    seeds: list[Seed] = []
    seen: set[str] = set()
    queue, fetched = list(found), 0
    while queue and fetched < max_files and len(seeds) < max_urls:
        url, how = queue.pop(0)
        zipped = url.lower().endswith(".gz")
        if url in seen or (zipped and not read_gz):
            continue
        seen.add(url)
        try:
            if not _robots_allows(client, url, user_agent):
                continue
            r = client.get(url, follow_redirects=True, timeout=30)
        except httpx.HTTPError:
            continue
        if r.status_code != 200:
            continue
        text = r.text
        if zipped:
            try:
                text = gzip.decompress(r.content).decode("utf-8", errors="replace")
            except (OSError, EOFError):
                continue
        if "<" not in text[:200]:
            continue
        fetched += 1
        locs = [urljoin(url, u) for u in _loc(text)]
        if "<sitemapindex" in text[:2000].lower():
            queue += [(u, how) for u in locs]
        else:
            seeds += [Seed(u, how) for u in locs]
    return seeds[:max_urls]


def citation_seeds(urls: list[str], hosts: set[str] | frozenset[str]) -> list[Seed]:
    """The agency's Citation Sheet URLs that sit on one of its own hosts (or a sub-domain of one)."""
    out = []
    for u in dict.fromkeys(urls):
        host = site_of(u)
        if host and any(host == h or host.endswith("." + h) for h in hosts):
            out.append(Seed(u, "citation sheet"))
    return out
