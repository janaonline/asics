"""EVALUATION ONLY: scores a Decisions-API replay (decision_replay.py) against the links the team cited.

The team's links are read HERE and nowhere in the model side. The matcher is the Eval page's own, after the slug fix:
`scoring.compare.normalise_url` (exact) or `eval_view.tolerant_key` (slug and %20 tolerant), same agency.

Threshold grid: a (page, question) pair is "kept" when p_yes >= P and confidence >= C. For a yes/no question the
confidence is max(p, 1 - p) (Google's docs), so for P >= 0.5 a pair that passes P passes every C <= P; C only bites
when C > P. The grid is reported in full anyway.
"""

import secrets
from collections import defaultdict
from dataclasses import dataclass, field

from asics_agent import eval_view
from asics_agent.decision_replay import Reply, SavedPage
from asics_agent.link_replay import guard_token
from asics_agent.scoring.compare import normalise_url

GRID = (0.5, 0.6, 0.7, 0.8, 0.9)
NOISE_CAP = 0.30  # "best": the highest recall among cells where at most this share of the other pages pass


@dataclass
class Target:
    agency: str
    url: str
    key: str
    questions: list


def team_targets(city: str, agencies: list[str]) -> list[Target]:
    tl = eval_view.team_links(eval_view.eval_rows(city))
    return [Target(a, info["url"], key, list(info["questions"])) for (c, a, key), info in tl.items() if a in agencies]


def forbidden_strings(targets: list[Target]) -> tuple[list[str], str]:
    """What must never be in a request outside the page body: every team link as a prompt token, and a random canary
    that is held only here (the self-test puts it in a request and expects the guard to refuse)."""
    canary = "CANARY-" + secrets.token_hex(6)
    return [guard_token(t.url) for t in targets] + [t.url for t in targets] + [canary], canary


def team_page_map(pages: list[SavedPage], targets: list[Target]) -> dict[int, set]:
    """{page id: the question codes the team cited that page for}, by the Eval page's matcher."""
    out: dict[int, set] = {}
    for t in targets:
        want, tol = t.key, eval_view.tolerant_key(t.url)
        for p in pages:
            if p.agency != t.agency:
                continue
            urls = [u for u in (p.url, p.final_url) if u]
            if any(normalise_url(u) == want or eval_view.tolerant_key(u) == tol for u in urls):
                out.setdefault(p.id, set()).update(t.questions)
    return out


def passes(answer, p_min: float, c_min: float) -> bool:
    return answer[0] >= p_min and answer[1] >= c_min


@dataclass
class Cell:
    variant: str
    p: float
    c: float
    pairs_asked: int = 0
    pairs_hit: int = 0
    team_pages: int = 0
    team_pages_hit: int = 0
    other_pages: int = 0
    other_pages_pass: int = 0
    other_pairs_pass: int = 0
    hit_page_ids: set = field(default_factory=set)

    @property
    def recall(self) -> float:
        return self.pairs_hit / self.pairs_asked if self.pairs_asked else 0.0

    @property
    def noise(self) -> float:
        return self.other_pages_pass / self.other_pages if self.other_pages else 0.0


def score(replies: list[Reply], team: dict[int, set], sample_ids: list[int]) -> dict[tuple, Cell]:
    """{(variant, P, C): Cell}. Only replies without an error count. A team pair whose question was not asked for that
    agency's type is not in `pairs_asked`."""
    cells: dict[tuple, Cell] = {}
    for rep in replies:
        if rep.error or not rep.answers:
            continue
        for p in GRID:
            for c in GRID:
                cell = cells.setdefault((rep.variant, p, c), Cell(rep.variant, p, c))
                if rep.page_id in team:
                    cell.team_pages += 1
                    asked = [q for q in team[rep.page_id] if q in rep.answers]
                    hits = [q for q in asked if passes(rep.answers[q], p, c)]
                    cell.pairs_asked += len(asked)
                    cell.pairs_hit += len(hits)
                    if hits:
                        cell.team_pages_hit += 1
                        cell.hit_page_ids.add(rep.page_id)
                else:
                    cell.other_pages += 1
                    n = sum(1 for a in rep.answers.values() if passes(a, p, c))
                    cell.other_pages_pass += n > 0
                    cell.other_pairs_pass += n
    return cells


def best_cell(cells: dict[tuple, Cell], noise_cap: float = NOISE_CAP) -> Cell | None:
    ok = [c for c in cells.values() if c.noise <= noise_cap and c.pairs_asked]
    if not ok:
        return None
    return max(ok, key=lambda c: (c.recall, -c.noise, c.p, c.c))


def twin_report(replies: list[Reply], twins: list[tuple[int, int]], p: float, c: float) -> dict:
    """Per variant: for the English/Kannada twin pairs, how often the two pages pass the same questions."""
    by = defaultdict(dict)
    for r in replies:
        if not r.error and r.answers:
            by[r.variant][r.page_id] = {q for q, a in r.answers.items() if passes(a, p, c)}
    out = {}
    for v, got in by.items():
        pairs = [(got[e], got[k]) for e, k in twins if e in got and k in got]
        if not pairs:
            continue
        inter = sum(len(e & k) for e, k in pairs)
        union = sum(len(e | k) for e, k in pairs)
        out[v] = {
            "twin pairs": len(pairs),
            "English passes any": sum(1 for e, _ in pairs if e),
            "Kannada passes any": sum(1 for _, k in pairs if k),
            "same questions (overlap)": round(inter / union, 2) if union else 1.0,
            "Kannada only": sum(1 for e, k in pairs if k and not e),
            "English only": sum(1 for e, k in pairs if e and not k),
        }
    return out


def cleaning_losses(cells: dict[tuple, Cell], raw: str, clean: str, p: float, c: float) -> tuple[set, set]:
    """(team pages the raw variant kept that the cleaned one lost, the reverse) at one threshold."""
    a = cells.get((raw, p, c))
    b = cells.get((clean, p, c))
    ra, rb = (a.hit_page_ids if a else set()), (b.hit_page_ids if b else set())
    return ra - rb, rb - ra


# -- noise ceilings, real tokens, groups -------------------------------------------------------------------------
CEILINGS = (0.03, 0.05, 0.10, 0.30)
ASSESSOR_USD_PER_PAGE = 0.027  # costs.ASSESSOR_USD_PER_PAGE: measured on the 15 Dec baseline; an estimate here


def best_at_ceiling(cells: dict[tuple, Cell], variant: str, ceiling: float) -> Cell | None:
    """The cell of `variant` with the best recall among those where at most `ceiling` of the other pages pass
    (ties: fewer other pages passing, then the higher P and C). None when no cell is under the ceiling."""
    ok = [c for k, c in cells.items() if k[0] == variant and c.pairs_asked and c.noise <= ceiling]
    return max(ok, key=lambda c: (c.recall, -c.noise, c.p, c.c)) if ok else None


def ceiling_rows(cells: dict[tuple, Cell], variants: list[str], pages_per_agency: int = 800, agencies: int = 3) -> list[dict]:
    """One row per variant and ceiling. The kept-pages figure applies the other-pages pass rate to `pages_per_agency`
    pages (an estimate: the sample is random pages, the real crawl is not)."""
    rows = []
    for v in variants:
        for ceil in CEILINGS:
            b = best_at_ceiling(cells, v, ceil)
            row = {"Variant": v, "Noise ceiling": f"{ceil:.0%}"}
            if b is None:
                rows.append({**row, "Best recall": "none under the ceiling", "P": "-", "C": "-", "Other pages passing": "-",
                             f"Kept per agency ({pages_per_agency} pages)": "-", "Assessor USD per agency": "-", f"Assessor USD, {agencies} agencies": "-"})
                continue
            kept = b.noise * pages_per_agency
            rows.append({
                **row, "Best recall": f"{b.pairs_hit}/{b.pairs_asked} ({b.recall:.0%})", "P": b.p, "C": b.c,
                "Other pages passing": f"{b.other_pages_pass}/{b.other_pages} ({b.noise:.1%})",
                f"Kept per agency ({pages_per_agency} pages)": round(kept),
                "Assessor USD per agency": f"${kept * ASSESSOR_USD_PER_PAGE:,.2f}",
                f"Assessor USD, {agencies} agencies": f"${kept * ASSESSOR_USD_PER_PAGE * agencies:,.2f}",
            })  # fmt: skip
    return rows


def token_check(replies: list[Reply], est_by_call: dict, pages: dict, price_per_million: float) -> list[dict]:
    """Per variant and page language: our estimate of the input tokens against Google's `total_input_tokens` (the replies
    whose count came from Google, not from our own estimate). 'Off' = (estimate - real) / real; negative = we guessed low."""
    agg: dict = defaultdict(lambda: [0, 0, 0])
    for r in replies:
        if r.error or r.estimated or not r.input_tokens or (r.variant, r.page_id) not in est_by_call:
            continue
        pg = pages[r.page_id]
        for lang in (pg.language, "all"):
            a = agg[(r.variant, lang)]
            a[0] += 1
            a[1] += est_by_call[(r.variant, r.page_id)]
            a[2] += r.input_tokens
    rows = []
    for (v, lang), (n, est, real) in sorted(agg.items()):
        rows.append({
            "Variant": v, "Pages": {"en": "English", "kn": "Kannada", "all": "All"}[lang], "Calls": n,
            "Our estimate (tokens)": f"{est:,}", "Google's count (tokens)": f"{real:,}",
            "Estimate off by": f"{(est - real) / real:+.0%}", "Real USD": f"${real * price_per_million / 1e6:.4f}",
        })  # fmt: skip
    return rows


def group_of(page) -> str:
    return "Documents (PDF etc.)" if page.kind == "doc" else ("Kannada team pages" if page.language == "kn" else "English team pages")


def group_recall(replies: list[Reply], team: dict[int, set], pages: dict, p: float, c: float) -> list[dict]:
    """Recall of the team pairs per variant at one threshold, split into English pages, Kannada pages and documents."""
    agg: dict = defaultdict(lambda: [0, 0, 0, 0])  # pages, pages hit, pairs asked, pairs hit
    for r in replies:
        if r.error or not r.answers or r.page_id not in team:
            continue
        asked = [q for q in team[r.page_id] if q in r.answers]
        hits = [q for q in asked if passes(r.answers[q], p, c)]
        a = agg[(r.variant, group_of(pages[r.page_id]))]
        a[0] += 1
        a[1] += bool(hits)
        a[2] += len(asked)
        a[3] += len(hits)
    return [
        {"Variant": v, "Group": g, "Team pages": a[0], "Pages with a hit": a[1],
         "Pairs hit / asked": f"{a[3]}/{a[2]}", "Recall": f"{a[3] / a[2]:.0%}" if a[2] else "-"}
        for (v, g), a in sorted(agg.items())
    ]  # fmt: skip
