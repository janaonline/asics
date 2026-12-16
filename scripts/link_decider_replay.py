"""Offline replay of the link decision hook (free: no network, no model, no crawl).

Feeds a saved home page through crawl/decide.py and prints the top links it would open first.
  BWSSB   the home page saved by an earlier run (--baseline, read only) and its old 15-page menu crawl
  fixtures  tests/fixtures/websites/<site>/home.html (Bengaluru sites only; Bhubaneswar sites are skipped)

EVALUATION ONLY: data/eval_set.yaml is read here (never in the hook) to see where the pages the team cited rank.

    uv run python scripts/link_decider_replay.py --baseline ~/asics_clean_run_baseline_15dec
"""

import argparse
import re
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from asics_agent.crawl import decide, pages  # noqa: E402
from asics_agent.links import crawl as old_crawl  # noqa: E402
from asics_agent.links.accessibility import site_of  # noqa: E402
from asics_agent.links.fetch_chain import norm_key  # noqa: E402

TOP = 15
SKIP_FIXTURES = ("bhubaneswar", "crut")  # the TEST city: not reported until asked


def home_url_of(txt: Path) -> str:
    m = re.search(r"SOURCE URL:\s*(\S+)", txt.read_text(encoding="utf-8", errors="replace")[:500])
    return m.group(1) if m else ""


def show(name: str, html: str, home: str, cited: list[str] | None = None, old_captured: set | None = None):
    hosts = frozenset({site_of(home)})
    links = pages.extract(html, home, hosts)
    menu = [lk for lk in links if lk.in_menu]
    decider = decide.load_decider()
    qctx = decide.QuestionContext.from_requirements()
    ranked = decide.rank(menu, decider, qctx)
    top = ranked[:TOP]
    url_only = sum("url match" in d.reason for _, d in top)
    never = sum(d.score < 0 for _, d in top)
    above = sum(d.score >= decider.threshold for _, d in ranked)
    print(f"\n=== {name}: {len(links)} links, {len(menu)} menu links, {above} at or above the threshold ===")
    for i, (lk, d) in enumerate(top, 1):
        print(f"{i:2}. {d.score:4.1f} conf {d.confidence:.2f}  {lk.text[:38]:38} {lk.url}  [{d.reason}]")
    print(f"Top {TOP}: URL-only matches {url_only}, never-fetch {never}, fallback {decide.fallback_steps(ranked, decider.threshold) or 'not needed'}")
    new_keys = [norm_key(lk.url) for lk, _ in top]
    plan = old_crawl.plan_crawl(html, home, TOP)
    old_keys = [norm_key(lk.url) for lk in plan.selected]
    print(f"Old menu crawl (links/crawl.py plan_crawl, cap {TOP}): selected {len(old_keys)} of {plan.menu_links} menu links")
    if old_captured is not None:
        got = [k for k in old_keys if k in old_captured]
        print(f"  captured, rebuilt from the baseline Sources rows (the run's own note says 9): {len(got)}")
        print(f"  of the {len(old_captured & set(norm_key(lk.url) for lk in menu))} captured menu links, still in the new top {TOP}: "
              f"{len([k for k in got if k in new_keys])}")
    print(f"  old selection also in the new top {TOP}: {len(set(old_keys) & set(new_keys))}; new only: {len(set(new_keys) - set(old_keys))}")
    if cited is not None:
        pos = {norm_key(lk.url): i for i, (lk, _) in enumerate(ranked, 1)}
        print(f"Cited by the team (eval_set.yaml, evaluation only): {len(cited)} page(s)")
        for u in cited:
            k = norm_key(u)
            where = f"rank {pos[k]} of {len(ranked)} menu links" if k in pos else "not a home-page menu link (needs a second hop)"
            print(f"   {where}{' (old selection: yes)' if k in old_keys else ''}  {u}")


def baseline_captured(base: Path) -> set:
    """Menu pages the baseline run opened and kept (its Sources rows with saved content). Read only."""
    db = base / "Parastatal" / "cities" / "Bengaluru" / "links.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute(
        "select url, content_path from sources where parastatal_id='BWSSB' and content_path not in ('None','')"
    ).fetchall()
    return {norm_key(u) for u, c in rows if c}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, help="a saved earlier run (read only)")
    base = Path(ap.parse_args().baseline).expanduser()
    ev = yaml.safe_load((ROOT / "data" / "eval_set.yaml").read_text(encoding="utf-8"))["rows"]
    cited = sorted({u for r in ev if r["city"] == "Bengaluru" and r["parastatal"] == "BWSSB" for u in r["human_sources"]})
    html = next((base / "Parastatal/cities/Bengaluru/evidence").glob("ca47c8910d38fdb5.html"))
    show("BWSSB (saved home page of the baseline run)", html.read_text(encoding="utf-8", errors="replace"),
         "https://bwssb.karnataka.gov.in/en", cited, baseline_captured(base))
    for d in sorted((ROOT / "tests/fixtures/websites").iterdir()):
        if any(s in d.name for s in SKIP_FIXTURES):
            continue
        show(f"fixture {d.name}", (d / "home.html").read_text(encoding="utf-8", errors="replace"),
             home_url_of(d / "home.txt"))


if __name__ == "__main__":
    main()
