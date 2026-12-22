"""EVALUATION ONLY: scores the picks of a link-choosing model (link_replay.py) against the links the team cited.

The team's links (data/eval_set.yaml `human_sources`) are read HERE and nowhere in the model side. The matching key is
the Eval page's own (`eval_view.team_links`, `eval_view._matches`, `scoring.compare.normalise_url`), so the totals
agree with it (Bengaluru: 64 links = BDA 12 + BMTC 29 + BWSSB 23).

Each team link gets a state from the saved run, read only:
  found      covered in the run's Citation Sheet by the Eval page's own test (same address, or the same document)
  queued     seen by the old site crawl and never opened (the "stayed queued" pages)
  read       opened by the old crawl but not in the sheet
  not seen   not among the pages the old crawl knew
and a flag "in the links used" (the full map or the saved crawl database the replay worked from).
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from asics_agent import eval_view
from asics_agent.crawl import decide, pages
from asics_agent.link_replay import AgencyPicks, SiteLinks
from asics_agent.scoring.compare import normalise_url

FOUND, QUEUED, READ, NOT_SEEN = "found", "queued", "read", "not seen"


@dataclass
class Golden:
    agency: str
    url: str
    key: str
    questions: list
    state: str = NOT_SEEN
    link_id: int | None = None  # the row of the links used, when the link is in them (the exact address)
    non_english: bool = False
    tolerant_id: int | None = None  # the row found only by the slug-tolerant key (never set when link_id is)
    slug_found: bool = False  # in the Citation Sheet only by the slug-tolerant key (the exact state is unchanged)


def _old_status(folder: Path, agency: str) -> dict:
    db = folder / "crawl" / f"{agency}.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {normalise_url(u): s for u, s in con.execute("SELECT url, status FROM pages")}
    finally:
        con.close()


def golden_links(run_dir: Path | str, city: str, sites: dict[str, SiteLinks]) -> dict[str, list[Golden]]:
    """{agency: [Golden]} for the agencies in `sites`."""
    from asics_agent.link_replay import _folder
    from asics_agent.sources_workbook import read_sources_workbook

    folder = _folder(run_dir, city)
    book = next(iter(sorted(folder.glob("*_Sources.xlsx"))))
    _, cits, _ = read_sources_workbook(book, folder / "evidence")
    tl = eval_view.team_links(eval_view.eval_rows(city))
    out: dict[str, list[Golden]] = {}
    for agency, site in sites.items():
        status = _old_status(folder, agency)
        index = {normalise_url(r.url): r for r in site.links}
        tindex = {eval_view.tolerant_key(r.url): r for r in site.links}
        for (c, a, key), info in tl.items():
            if a != agency:
                continue
            out.setdefault(agency, []).append(
                golden_for_link(agency, info["url"], key, info["questions"], cits, status, index, tindex)
            )
    return out


def golden_for_link(agency, url, key, questions, cits, status, index, tindex) -> Golden:
    """One team link: its exact state (the Eval page's own test, so the numbers agree) and, apart from it, what the
    slug-tolerant key (eval_view.tolerant_key) adds: a Citation Sheet row, or a link of the links used."""
    g = Golden(agency, url, key, questions)
    kind, _ = eval_view._kind(cits, agency, url)
    st = status.get(key)
    g.state = FOUND if kind in eval_view.COVERED else (QUEUED if st == "queued" else READ if st else NOT_SEEN)
    row = index.get(key)
    if row is not None:
        g.link_id, g.non_english = row.id, row.is_non_english
    elif (trow := tindex.get(eval_view.tolerant_key(url))) is not None:
        g.tolerant_id, g.non_english = trow.id, trow.is_non_english
    if g.state != FOUND:
        g.slug_found = bool(eval_view.slug_hit(cits, agency, url))
    return g


# -- the rules decider on the same links (free) -----------------------------------------------------------------
def rules_scores(site: SiteLinks) -> list[tuple[int, float]]:
    """(link id, score) for every link but the home page, scored alone (no repeat penalty), best first."""
    d = decide.load_decider()
    qctx = decide.QuestionContext.from_requirements()
    out = []
    for r in site.links:
        if r.depth == 0:
            continue
        lk = pages.PageLink(r.url, r.anchor, r.in_menu, r.id, pages.classify(r.anchor, r.url), depth=r.depth, language=r.language)
        out.append((r.id, d.decide(lk, qctx, decide.SiteContext()).score))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


@dataclass
class AgencyScore:
    agency: str
    golden: list = field(default_factory=list)
    model_picked: set = field(default_factory=set)  # link ids the model chose for any question
    model_pairs: int = 0  # (team link, question) pairs where the model picked that link for that question
    pairs: int = 0
    rules_at: set = field(default_factory=set)  # ids at or above the rules threshold
    rules_top: set = field(default_factory=set)  # the best K by the rules, K = the model's distinct picks


def score_agency(site: SiteLinks, golden: list[Golden], picks: AgencyPicks | None) -> AgencyScore:
    sc = AgencyScore(site.agency, golden)
    scored = rules_scores(site)
    threshold = decide.load_decider().threshold
    sc.rules_at = {i for i, s in scored if s >= threshold}
    if picks is not None:
        by_q = {code: {p["id"] for p in ps} for code, ps in picks.picks.items()}
        sc.model_picked = set().union(*by_q.values()) if by_q else set()
        for g in golden:
            if g.link_id is None:
                continue
            for q in g.questions:
                if q in by_q:
                    sc.pairs += 1
                    sc.model_pairs += g.link_id in by_q[q]
        sc.rules_top = {i for i, _ in scored[: len(sc.model_picked)]}
    return sc


def _n(gs, pred) -> int:
    return sum(1 for g in gs if pred(g))


def coverage_table(scores: list[AgencyScore]) -> list[dict]:
    """Free: the team's links per agency, by state, and how many are in the links used."""
    rows = []
    for s in scores:
        g = s.golden
        rows.append({
            "Agency": s.agency, "Team links": len(g),
            "Found by the app": _n(g, lambda x: x.state == FOUND),
            "Seen, stayed queued": _n(g, lambda x: x.state == QUEUED),
            "Read, not cited": _n(g, lambda x: x.state == READ),
            "Not seen by the old crawl": _n(g, lambda x: x.state == NOT_SEEN),
            "In the links used": _n(g, lambda x: x.link_id is not None),
            "In the links used, non-English": _n(g, lambda x: x.link_id is not None and x.non_english),
            "Found, slug tolerant": _n(g, lambda x: x.slug_found),
            "Found incl. slug-tolerant": _n(g, lambda x: x.state == FOUND or x.slug_found),
            "In the links used, slug tolerant": _n(g, lambda x: x.tolerant_id is not None),
            "In the links used incl. slug-tolerant": _n(g, lambda x: x.link_id is not None or x.tolerant_id is not None),
        })  # fmt: skip
    return _with_total(rows)


def _with_total(rows: list[dict]) -> list[dict]:
    tot = {"Agency": "All"}
    for k in rows[0]:
        if k != "Agency":
            tot[k] = sum(r[k] for r in rows)
    return [*rows, tot]


def result_table(scores: list[AgencyScore], picks: dict[str, AgencyPicks]) -> list[dict]:
    rows = []
    for s in scores:
        p = picks.get(s.agency)
        present = [g for g in s.golden if g.link_id is not None]
        near = [g for g in s.golden if g.link_id is None and g.tolerant_id is not None]
        hit_near = lambda ids: _n(near, lambda g: g.tolerant_id in ids)  # noqa: E731
        hit = lambda ids, pred=lambda g: True: _n(present, lambda g: g.link_id in ids and pred(g))  # noqa: E731
        rows.append({
            "Agency": s.agency,
            "Questions with picks": sum(1 for v in (p.picks if p else {}).values() if v),
            "Distinct pages picked": len(s.model_picked),
            "Team links in the links used": len(present),
            "Model: team links picked": hit(s.model_picked),
            "Model: right link for the right question": s.model_pairs,
            "Question-link pairs": s.pairs,
            "Team links in the links used incl. slug-tolerant": len(present) + len(near),
            "Model: team links picked incl. slug-tolerant": hit(s.model_picked) + hit_near(s.model_picked),
            "Model: picked of 'found'": hit(s.model_picked, lambda g: g.state == FOUND),
            "Model: picked of 'stayed queued'": hit(s.model_picked, lambda g: g.state == QUEUED),
            "Model: picked of 'read/not seen'": hit(s.model_picked, lambda g: g.state in (READ, NOT_SEEN)),
            "Rules (at threshold): picked": hit(s.rules_at),
            "Rules at threshold: pages": len(s.rules_at),
            "Rules top-K (same K): picked": hit(s.rules_top),
            "Model: non-English team links picked": hit(s.model_picked, lambda g: g.non_english),
            "Rules (at threshold): non-English picked": hit(s.rules_at, lambda g: g.non_english),
            "Non-English team links in the links used": _n(present, lambda g: g.non_english),
        })  # fmt: skip
    return _with_total(rows)


def markdown(title: str, tables: dict[str, list[dict]], notes: list[str]) -> str:
    out = [f"# {title}", ""]
    for name, rows in tables.items():
        out += [f"## {name}", ""]
        if rows:
            cols = list(rows[0])
            out += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            out += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
        out.append("")
    out += ["## Notes", "", *[f"- {n}" for n in notes], ""]
    return "\n".join(out)
