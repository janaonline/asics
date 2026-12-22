"""The Decisions API client with a FAKE transport: no key is sent anywhere, no Google call is made."""

import json

import httpx
import pytest

from asics_agent import gemini, usage
from asics_agent import gemini_decisions as gd

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"


def reply(answers=None, tokens=1000, status=200, usage_block=True):
    answers = answers if answers is not None else {"Q1": {"type": "noul", "noul": 0.9, "confidence": 0.9}}
    body = {"answers": answers}
    if usage_block:
        body["usage"] = {"total_input_tokens": tokens, "total_output_tokens": 0, "total_tokens": tokens,
                         "input_tokens_by_modality": [{"modality": "text", "tokens": tokens}]}
    return httpx.Response(status, json=body)


def client(handler, **kw):
    kw.setdefault("sleep", lambda s: None)
    return gd.GeminiDecisions(env={"GEMINI_API_KEY": KEY}, transport=httpx.MockTransport(handler), **kw)


Q = {"Q1": gd.noul_question("Does the page hold the budget?")}


def test_a_missing_key_gives_a_clear_message_with_no_value():
    with pytest.raises(gemini.GeminiKeyMissing, match="GEMINI_API_KEY"):
        gd.GeminiDecisions(env={})


def test_the_request_has_the_documented_shape_and_the_key_is_only_in_the_header():
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), key=request.headers.get("x-goog-api-key"), body=json.loads(request.content), method=request.method)
        return reply()

    c = client(handler)
    c.decide("page text\n", Q, est_input_tokens=500)
    assert seen["method"] == "POST" and seen["url"] == "https://generativelanguage.googleapis.com/v1beta/decisions"
    assert seen["key"] == KEY and KEY not in seen["url"] and "?" not in seen["url"]
    assert seen["body"] == {"model": "gemini-decision-2", "input": "page text\n",
                            "questions": {"Q1": {"type": "noul", "instructions": "Does the page hold the budget?"}}}
    assert KEY not in repr(c) and KEY not in json.dumps(seen["body"])


def test_criteria_are_sent_only_when_given():
    q = gd.noul_question("x", true_description="yes means this", false_description="no means that")
    assert q["criteria"] == {"true_description": "yes means this", "false_description": "no means that"}
    assert "criteria" not in gd.noul_question("x")


def test_the_answer_is_the_yes_probability_and_the_confidence():
    r = client(lambda req: reply({"Q1": {"type": "noul", "noul": 0.97, "confidence": 0.97}})).decide("t\n", Q)
    a = r.answers["Q1"]
    assert (a.p_yes, a.confidence) == (0.97, 0.97)
    assert a.says_yes(0.9, 0.9) and not a.says_yes(0.99)
    low = gd.Answer("Q1", 0.03, 0.97)  # a confident NO: the confidence of a yes/no question is max(p, 1 - p)
    assert not low.says_yes(0.5, 0.9)


def test_the_price_is_on_file_and_the_cost_is_the_input_tokens_only():
    assert gd.price_per_million("gemini-decision-2") == 0.10 and gd.price_per_million("gemini-decision-1") == 0.10
    usage.METER.reset()
    r = client(lambda req: reply(tokens=2_000_000)).decide("t\n", Q)
    assert r.usd == pytest.approx(0.20) and not r.estimated and r.input_tokens == 2_000_000
    usage.METER.reset()


def test_a_call_is_counted_under_its_own_agent_name_with_a_price():
    usage.METER.reset()
    client(lambda req: reply(tokens=5000)).decide("t\n", Q)
    row = usage.METER.by_agent["decision-page · gemini-decision-2"]
    assert row.calls == 1 and row.input == 5000 and row.output == 0
    assert "no price on file" not in " ".join(usage.METER.lines())
    usage.METER.reset()


def test_without_a_token_count_in_the_reply_our_estimate_is_used_and_marked():
    r = client(lambda req: reply(usage_block=False)).decide("t\n", Q, est_input_tokens=3000)
    assert r.estimated and r.input_tokens == 3000 and r.usd == pytest.approx(0.0003)


def test_the_spend_cap_refuses_before_anything_is_sent():
    sent = []
    spend = gd.Spend(max_usd=0.001)
    c = client(lambda req: sent.append(1) or reply(), budget=spend)
    with pytest.raises(gemini.BudgetExceeded):
        c.decide("t\n", Q, est_input_tokens=100_000)  # about $0.01 > $0.001
    assert sent == []


def test_the_spend_cap_counts_what_each_call_cost():
    spend = gd.Spend(max_usd=0.0005)
    c = client(lambda req: reply(tokens=3000), budget=spend)  # $0.0003 each
    c.decide("t\n", Q, est_input_tokens=3000)
    assert spend.spent == pytest.approx(0.0003) and spend.calls == 1
    with pytest.raises(gemini.BudgetExceeded):
        c.decide("t\n", Q, est_input_tokens=3000)


def test_an_input_over_the_limit_is_refused_and_nothing_is_sent():
    sent = []
    c = client(lambda req: sent.append(1) or reply())
    with pytest.raises(gd.InputTooLarge):
        c.decide("t\n", Q, est_input_tokens=gd.INPUT_TOKEN_LIMIT + 1)
    assert sent == []


def test_the_number_and_the_keys_of_the_questions_are_checked():
    c = client(lambda req: reply())
    with pytest.raises(gd.DecisionError):
        c.decide("t\n", {})
    with pytest.raises(gd.DecisionError):
        c.decide("t\n", {f"Q{i}": Q["Q1"] for i in range(gd.MAX_QUESTIONS + 1)})
    with pytest.raises(gd.DecisionError, match="key"):
        c.decide("t\n", {"UPD 1a": Q["Q1"]})


def test_question_codes_become_keys_and_two_codes_may_not_share_one():
    assert gd.question_key("UPD 3a") == "UPD_3a" and gd.question_key("SC 6a") == "SC_6a"
    assert gd.question_keys(["UPD 3a", "DPG 4b"]) == {"UPD_3a": "UPD 3a", "DPG_4b": "DPG 4b"}
    with pytest.raises(gd.DecisionError, match="same key"):
        gd.question_keys(["UPD 3a", "UPD_3a"])
    assert len(gd.question_key("X" * 100)) == 64


@pytest.mark.parametrize(
    "answers",
    [
        {},  # the question is missing
        {"Q1": {"type": "choice", "choice": "a", "confidence": 0.5}},  # another type
        {"Q1": {"type": "noul", "noul": 1.5, "confidence": 0.9}},  # outside 0..1
        {"Q1": {"type": "noul", "noul": "high", "confidence": 0.9}},  # not a number
        {"Q1": {"type": "noul", "noul": 0.9}},  # no confidence
    ],
)
def test_a_reply_that_does_not_answer_every_question_is_an_error_never_a_silent_zero(answers):
    with pytest.raises(gd.DecisionError):
        client(lambda req: reply(answers)).decide("t\n", Q)


def test_a_blocked_input_is_its_own_error_with_the_reason():
    blocked = httpx.Response(200, json={"prompt_feedback": {"block_reason": "safety"}})
    with pytest.raises(gd.DecisionBlocked, match="safety"):
        client(lambda req: blocked).decide("t\n", Q)


def test_429_and_5xx_are_tried_again_and_a_400_is_not():
    calls = []

    def flaky(req):
        calls.append(1)
        return httpx.Response(429, text="slow down") if len(calls) < 3 else reply()

    assert client(flaky).decide("t\n", Q).answers["Q1"].p_yes == 0.9 and len(calls) == 3
    calls.clear()
    with pytest.raises(gd.DecisionError, match="400"):
        client(lambda req: calls.append(1) or httpx.Response(400, text="bad")).decide("t\n", Q)
    assert len(calls) == 1
    calls.clear()
    with pytest.raises(gd.DecisionError, match="after 3 tries"):
        client(lambda req: calls.append(1) or httpx.Response(503, text="down")).decide("t\n", Q)
    assert len(calls) == 3


def test_an_error_never_holds_the_key_or_an_address_query():
    echo = httpx.Response(403, text=f"bad key {KEY} at https://generativelanguage.googleapis.com/v1beta/decisions?key={KEY}")
    with pytest.raises(gd.DecisionError) as e:
        client(lambda req: echo).decide("t\n", Q)
    assert KEY not in str(e.value) and "?key" not in str(e.value)

    def boom(req):
        raise httpx.ConnectError(f"cannot reach https://x.example/d?key={KEY}")

    with pytest.raises(gd.DecisionError) as e2:
        client(boom).decide("t\n", Q)
    assert KEY not in str(e2.value) and "?key" not in str(e2.value)
