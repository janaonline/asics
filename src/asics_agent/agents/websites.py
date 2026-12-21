"""Stage 2b: an official website found by the source search goes back to the Parastatals sheet.

The website profiler (parastatal_discovery.py) may find no website, while the source finder later saves
the agency's home page as a Citation Sheet row ("Official Parastatal Website"). Nothing used to link the
two, so the Parastatals sheet said "Not confirmed" for an agency whose home page was in the Citation
Sheet. Here that row is rated by the same website check as any other candidate, on the copy already
saved (plain code: no model, no network), and becomes the agency's website, "confirmed" or "proposed" by
the rules in links/trust.py. A website the profiler or a person already set is never replaced.
"""

from pathlib import Path

from asics_agent.links import marks
from asics_agent.links.english_page import is_english_url
from asics_agent.links.trust import best_official, host_of, rate_website, website_status
from asics_agent.models import AccessCheck, Issue, Parastatal, Source

WEBSITE_TYPES = {"official website", "official parastatal website"}
NO_WEBSITE = "no website could be confirmed as official"


def _saved_check(source: Source) -> AccessCheck:
    return AccessCheck(
        url=source.url,
        verification_status=source.verification_status,
        accessibility=source.accessibility,
        content_path=source.content_path,
        snapshot_path=source.snapshot_path,
        copy_type=source.copy_type,
    )


def _saved_english(p: Parastatal, sources: list[Source], url: str):
    """The agency's own saved English pages on the same host (no network): for the name proof."""

    def pages():
        for s in sources:
            if (
                s.parastatal_id == p.id
                and s.verification_status == "Verified"
                and s.snapshot_path
                and host_of(s.url) == host_of(url)
                and is_english_url(s.url)
                and Path(s.snapshot_path).is_file()
            ):
                yield s.url, Path(s.snapshot_path).read_text(encoding="utf-8", errors="ignore")

    return pages


def promote_finder_websites(
    parastatals: list[Parastatal],
    sources: list[Source],
    official_pages: list[tuple[str, str]],
    city: str,
    issues: list[Issue],
) -> tuple[list[Parastatal], list[Issue]]:
    """(parastatals, issues): agencies with no official website get the best website row the source
    finder saved for them. `issues` (the run's issues so far) lose the "no website" warning of an agency
    that now has one."""
    result, fixed = [], set()
    for p in parastatals:
        rows = [
            s
            for s in sources
            if s.parastatal_id == p.id
            and (s.source_type or "").strip().lower() in WEBSITE_TYPES
            and s.verification_status == "Verified"
            and not marks.cannot_support_zero(s.copy_type)  # an archived copy proves nothing
        ]
        if p.official_website or not rows:
            result.append(p)
            continue
        checks = sorted(
            (
                rate_website(
                    s.url,
                    _saved_check(s),
                    p.id,
                    p.name,
                    official_pages,
                    aliases=p.aliases,
                    city=city,
                    english_pages=_saved_english(p, sources, s.url),
                )
                for s in {s.url: s for s in rows}.values()
            ),
            key=lambda c: c.score,
            reverse=True,
        )
        best = best_official(checks)
        if best is None:
            result.append(p)
            continue
        status, reason = website_status(best, checks)
        result.append(
            p.model_copy(
                update={
                    "official_website": best.url,
                    "website_status": status,
                    "website_check": best,
                    "other_websites": [c for c in checks if c is not best] + p.other_websites,
                }
            )
        )
        fixed.add(p.id)
        issues = [i for i in issues if not (i.ref == p.id and NO_WEBSITE in i.message)]
        issues.append(
            Issue(
                phase="parastatal_checks",
                severity="info" if status == "confirmed" else "warning",
                ref=p.id,
                audience="team",
                message=f"{p.name}: the website {best.url} was found by the source search and added "
                f"as {status}"
                + (f" ({reason}). Please confirm it" if reason else "")
                + ". The site crawl uses it from the next Step 1 run.",
            )
        )
    return result, issues
