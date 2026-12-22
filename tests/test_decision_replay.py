"""The offline Decisions replay: model side (decision_replay) and scorer (eval_decision_replay). No network, no key."""

import json
import re
from pathlib import Path

import pytest

from asics_agent import decision_replay as dr
from asics_agent import decision_text as dt
from asics_agent import eval_decision_replay as ev
from asics_agent.crawl.decide import QuestionInfo
from asics_agent.gemini_decisions import Answer, Reply, Spend

QS = [QuestionInfo("DPG 1a", "Is there a budget?", "scored by x" * 20, "budget", "check"), QuestionInfo("SC 2", "Is there an RTI?")]


def page(i, url, text="word " * 300, agency="A1", kind="page", lang="en"):
    return dr.SavedPage(i, agency, url, kind, "", text, clean=text[: len(text) // 2], language=lang)


class FakeClient:
    def __init__(self, spend, p=0.9):
        self.spend, self.p, self.sent = spend, p, []

    def decide(self, input, questions, *, est_input_tokens=0, **_):
        self.spend.reserve_check(est_input_tokens * 1e-6)
        self.sent.append((input, questions))
        self.spend.add(est_input_tokens * 1e-6)
        return Reply({k: Answer(k, self.p, max(self.p, 1 - self.p)) for k in questions}, est_input_tokens * 1e-6, est_input_tokens)


def test_model_side_imports_no_evaluation_code():
    import ast

    tree = ast.parse(Path(dr.__file__).read_text(encoding="utf-8"))
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mods += [n.module or "", *[f"{n.module}.{a.name}" for a in n.names]]
    bad = [m for m in mods if re.search(r"eval_|scoring|human", m)]
    assert not bad, bad
    assert "human_sources" not in Path(dr.__file__).read_text(encoding="utf-8").replace("no team links", "")


def test_guard_refuses_a_forbidden_string_outside_the_page_body_only():
    sp = Spend(1.0)
    g = dr.GuardedDecisions(FakeClient(sp), ["CANARY-abc", "|/a/b|"])
    with pytest.raises(dr.LeakError):
        g.decide("page", {"Q": {"type": "noul", "instructions": "mentions canary-ABC"}})
    assert g._client.sent == []
    g.decide("this page quotes CANARY-abc and |/a/b|", {"Q": {"type": "noul", "instructions": "fine"}})
    assert len(g._client.sent) == 1


def test_sample_is_fixed_by_the_seed_and_holds_the_must_pages_and_twins():
    pages = [page(i, f"https://x/{i}/en") for i in range(0, 60)] + [page(100 + i, f"https://x/{i}/kn", lang="kn") for i in range(0, 60)]
    a = dr.choose_sample(pages, [3, 4], 30, seed=5, n_twin_pairs=4)
    b = dr.choose_sample(pages, [3, 4], 30, seed=5, n_twin_pairs=4)
    c = dr.choose_sample(pages, [3, 4], 30, seed=6, n_twin_pairs=4)
    assert a == b and a != c
    assert a[:2] == [3, 4] and len(a) == 32 and len(set(a)) == len(a)
    twins = dict(dr.twin_pairs(pages))
    assert sum(1 for i in a if i in twins and twins[i] in a) >= 4


def test_sample_skips_nearly_empty_pages():
    pages = [page(1, "https://x/1/en", "tiny"), *[page(i, f"https://x/{i}") for i in range(2, 20)]]
    assert 1 not in dr.choose_sample(pages, [], 18, seed=1, n_twin_pairs=0)


def test_plan_estimate_variants_and_order():
    pages = {1: page(1, "u1"), 2: page(2, "u2")}
    plans, pays = dr.build_plan(pages, [1, 2], {"A1": list(QS)})
    assert [(p.page_id, p.variant) for p in plans] == [(1, "A"), (1, "B"), (1, "C"), (1, "D"), (2, "A"), (2, "B"), (2, "C"), (2, "D")]
    est = dr.estimate_plan(plans, "gemini-decision-2")
    assert est["total"]["calls"] == 8
    assert est["A"]["tokens"] > est["B"]["tokens"] > est["C"]["tokens"]  # raw > cleaned, full > lean
    assert est["D"]["tokens"] > est["C"]["tokens"] and est["A"]["tokens"] > est["D"]["tokens"]
    assert est["total"]["usd"] == pytest.approx(est["total"]["tokens"] * 0.1 / 1e6)


def test_run_plan_saves_each_reply_stops_before_the_cap_and_resumes(tmp_path):
    pages = {i: page(i, f"u{i}") for i in range(1, 4)}
    plans, pays = dr.build_plan(pages, [1, 2, 3], {"A1": list(QS)}, "AB")
    out = tmp_path / "r.jsonl"
    one_call = plans[0].est_tokens * dr.SAFETY * 1e-6
    sp = Spend(one_call * 2.5)
    res = dr.run_plan(dr.GuardedDecisions(FakeClient(sp), []), plans, pages, pays, sp, out)
    assert len(res.replies) == 2 and "budget" in res.stopped
    assert len(out.read_text().splitlines()) == 2
    assert sp.spent <= sp.max_usd
    sp2 = Spend(1.0)
    res2 = dr.run_plan(dr.GuardedDecisions(FakeClient(sp2), []), plans, pages, pays, sp2, out)
    assert len(res2.replies) == 6 and res2.stopped == ""  # the two saved ones are not asked again
    assert len({(r.variant, r.page_id) for r in res2.replies}) == 6
    assert json.loads(out.read_text().splitlines()[0])["answers"]["DPG 1a"][0] == 0.9


def test_the_request_holds_no_address_and_the_questions_use_codes_as_keys():
    pages = {1: page(1, "https://secret.example/team-page")}
    plans, pays = dr.build_plan(pages, [1], {"A1": list(QS)}, "A")
    sp = Spend(1.0)
    cl = FakeClient(sp)
    dr.run_plan(dr.GuardedDecisions(cl, ["https://secret.example/team-page"]), plans, pages, pays, sp)
    inp, qs = cl.sent[0]
    assert "secret.example" not in inp and set(qs) == {"DPG_1a", "SC_2"}


def test_a_long_page_is_cut_to_the_first_window():
    pg = page(1, "u", "line of words here\n" * 40_000)
    text, cut = dr.page_text_for(pg, pg.raw, 5_000)
    assert cut and dt.estimate_tokens(text) <= 5_100


def test_scorer_recall_noise_and_cleaning_loss():
    team = {1: {"DPG 1a", "SC 2"}, 2: {"DPG 1a"}}
    R = dr.Reply
    replies = [
        R("A", 1, {"DPG 1a": [0.9, 0.9], "SC 2": [0.4, 0.6]}, 0, 0), R("A", 2, {"DPG 1a": [0.95, 0.95]}, 0, 0),
        R("A", 3, {"DPG 1a": [0.85, 0.85], "SC 2": [0.1, 0.9]}, 0, 0), R("A", 4, {"DPG 1a": [0.2, 0.8]}, 0, 0),
        R("B", 1, {"DPG 1a": [0.9, 0.9], "SC 2": [0.4, 0.6]}, 0, 0), R("B", 2, {"DPG 1a": [0.3, 0.7]}, 0, 0),
        R("B", 3, {"DPG 1a": [0.1, 0.9]}, 0, 0), R("B", 4, {"DPG 1a": [0.2, 0.8]}, 0, 0),
        R("B", 5, {}, 0, 0, error="boom"),
    ]
    cells = ev.score(replies, team, [1, 2, 3, 4])
    a = cells[("A", 0.7, 0.7)]
    assert (a.pairs_asked, a.pairs_hit, a.team_pages_hit) == (3, 2, 2)
    assert (a.other_pages, a.other_pages_pass, a.other_pairs_pass) == (2, 1, 1)
    assert a.recall == pytest.approx(2 / 3) and a.noise == 0.5
    assert cells[("A", 0.5, 0.9)].pairs_hit == 2 and ("B", 0.5, 0.5) in cells
    lost, gained = ev.cleaning_losses(cells, "A", "B", 0.7, 0.7)
    assert lost == {2} and gained == set()
    assert ev.best_cell({k: v for k, v in cells.items() if k[0] == "A"}, noise_cap=0.6).recall == pytest.approx(2 / 3)


def test_twin_report_counts_overlap():
    R = dr.Reply
    rep = [R("A", 1, {"q1": [0.9, 0.9], "q2": [0.9, 0.9]}, 0, 0), R("A", 2, {"q1": [0.9, 0.9], "q2": [0.1, 0.9]}, 0, 0)]
    t = ev.twin_report(rep, [(1, 2)], 0.7, 0.7)["A"]
    assert t["twin pairs"] == 1 and t["same questions (overlap)"] == 0.5 and t["English only"] == 0


def test_forbidden_strings_hold_every_team_link_and_a_canary():
    forb, canary = ev.forbidden_strings([ev.Target("A1", "https://x/y z", "k", ["Q"])])
    assert canary.startswith("CANARY-") and canary in forb and "https://x/y z" in forb and "|/y z|" in forb


def _cells():
    R = dr.Reply
    team = {1: {"DPG 1a", "SC 2"}}
    reps = [R("A", 1, {"DPG 1a": [0.95, 0.95], "SC 2": [0.55, 0.55]}, 0, 100)]
    # 20 other pages: 1 passes at 0.9, 3 more pass at 0.7, 6 more pass at 0.5
    for i, p in enumerate([0.95] + [0.75] * 3 + [0.55] * 6 + [0.1] * 10):
        reps.append(R("A", 10 + i, {"DPG 1a": [p, max(p, 1 - p)]}, 0, 100))
    return reps, team, ev.score(reps, team, [1])


def test_best_recall_under_each_noise_ceiling():
    _, _, cells = _cells()
    five = ev.best_at_ceiling(cells, "A", 0.05)  # 1/20 pass at P=0.9
    assert (five.p, five.pairs_hit, five.other_pages_pass) == (0.9, 1, 1)
    assert ev.best_at_ceiling(cells, "A", 0.03) is None
    thirty = ev.best_at_ceiling(cells, "A", 0.30)  # P=0.5 would give 2/2 but lets 50% through; ties go to the least noise
    assert (thirty.p, thirty.pairs_hit, thirty.other_pages_pass) == (0.9, 1, 1)
    assert ev.best_at_ceiling(cells, "A", 0.60).pairs_hit == 2
    rows = ev.ceiling_rows(cells, ["A"])
    assert [r["Noise ceiling"] for r in rows] == ["3%", "5%", "10%", "30%"]
    assert rows[0]["Best recall"].startswith("none") and rows[1]["Kept per agency (800 pages)"] == 40
    assert rows[1]["Assessor USD per agency"] == "$1.08" and rows[1]["Assessor USD, 3 agencies"] == "$3.24"


def test_token_check_splits_by_language_and_skips_estimated_counts():
    R = dr.Reply
    pages = {1: page(1, "u1"), 2: page(2, "u2", lang="kn")}
    reps = [R("A", 1, {"q": [0.9, 0.9]}, 0, 1000), R("A", 2, {"q": [0.9, 0.9]}, 0, 2000), R("A", 2, {"q": [0.9, 0.9]}, 0, 5, estimated=True)]
    est = {("A", 1): 900, ("A", 2): 3000}
    rows = {r["Pages"]: r for r in ev.token_check(reps, est, pages, 0.10)}
    assert rows["English"]["Estimate off by"] == "-10%" and rows["Kannada"]["Estimate off by"] == "+50%"
    assert rows["All"]["Calls"] == 2 and rows["All"]["Real USD"] == "$0.0003"


def test_group_recall_splits_english_kannada_and_documents():
    R = dr.Reply
    pages = {1: page(1, "u1"), 2: page(2, "u2", lang="kn"), 3: page(3, "u3", kind="doc")}
    team = {1: {"q"}, 2: {"q"}, 3: {"q"}}
    reps = [R("A", 1, {"q": [0.9, 0.9]}, 0, 1), R("A", 2, {"q": [0.2, 0.8]}, 0, 1), R("A", 3, {"q": [0.9, 0.9]}, 0, 1)]
    got = {r["Group"]: r["Recall"] for r in ev.group_recall(reps, team, pages, 0.7, 0.7)}
    assert got == {"English team pages": "100%", "Kannada team pages": "0%", "Documents (PDF etc.)": "100%"}


def test_the_header_option_adds_the_agency_name_and_title_and_the_guard_checks_them(tmp_path):
    pg = page(1, "u1")
    pg.title = "Annual Report 2024"
    pages = {1: pg}
    plain, pays = dr.build_plan(pages, [1], {"A1": list(QS)}, "D")
    head, _ = dr.build_plan(pages, [1], {"A1": list(QS)}, "D", names={"A1": "Test Water Board"})
    assert "WEBSITE OF" not in plain[0].input and "PAGE TITLE" not in plain[0].input  # run 1 unchanged
    assert "Test Water Board" in head[0].input and "Annual Report 2024" in head[0].input
    assert head[0].est_tokens > plain[0].est_tokens
    sp = Spend(1.0)
    client = FakeClient(sp)
    dr.run_plan(dr.GuardedDecisions(client, []), head, pages, pays, sp, tmp_path / "r.jsonl", names={"A1": "Test Water Board"})
    sent = client.sent[0][0]
    assert sent == head[0].input  # the live request is exactly the planned input
    pg.title = "see CANARY-abc"  # a header holding a forbidden string stops the call
    with pytest.raises(dr.LeakError):
        dr.run_plan(dr.GuardedDecisions(FakeClient(Spend(1.0)), ["canary-abc"]), head, pages, pays, Spend(1.0), None, names={"A1": "Test Water Board"})
