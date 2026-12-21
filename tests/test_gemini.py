"""The Gemini client with a FAKE transport: no key is sent anywhere, no Gemini call is made."""

import httpx
import pytest

from asics_agent import gemini, usage

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"


def reply(text='{"a": 1}', prompt=1000, out=200, cached=0, status=200):
    body = {
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": prompt, "candidatesTokenCount": out, "thoughtsTokenCount": 0, "cachedContentTokenCount": cached},
    }
    return httpx.Response(status, json=body)


def client(handler, **kw):
    return gemini.Gemini(env={"GEMINI_API_KEY": KEY}, transport=httpx.MockTransport(handler), **kw)


def test_a_missing_key_gives_a_clear_message_with_no_value():
    with pytest.raises(gemini.GeminiKeyMissing, match="GEMINI_API_KEY"):
        gemini.Gemini(env={})


def test_the_key_goes_in_a_header_never_in_the_address_and_never_in_the_repr():
    seen = {}

    def handler(request):
        seen["url"], seen["key"] = str(request.url), request.headers.get("x-goog-api-key")
        return reply()

    g = client(handler)
    assert g.generate("hi").json() == {"a": 1}
    assert seen["key"] == KEY and KEY not in seen["url"] and "?" not in seen["url"]
    assert "gemini-3.1-flash-lite:generateContent" in seen["url"]
    assert KEY not in repr(g)


def test_the_price_is_on_file_and_the_cost_is_computed_from_it():
    assert any(k.startswith("gemini-3.1-flash-lite") for k in usage.PRICES)
    # 1,000,000 in + 1,000,000 out = 0.25 + 1.50
    assert gemini.cost_of("gemini-3.1-flash-lite", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}) == pytest.approx(1.75)
    cached = {"input_tokens": 1_000_000, "output_tokens": 0, "input_token_details": {"cache_read": 1_000_000}}
    assert gemini.cost_of("gemini-3.1-flash-lite", cached) == pytest.approx(0.025)


def test_a_call_is_counted_in_the_usage_meter_with_a_price():
    usage.METER.reset()
    client(lambda r: reply(prompt=2000, out=100), agent="link-decider").generate("x")
    key = "link-decider · gemini-3.1-flash-lite"
    assert usage.METER.by_agent[key].calls == 1
    assert "no price on file" not in " ".join(usage.METER.lines())
    usage.METER.reset()


def test_the_budget_stops_the_next_call():
    b = gemini.Budget(max_usd=0.001)
    g = client(lambda r: reply(prompt=1_000_000, out=0), budget=b)  # costs $0.25
    g.generate("x")
    assert b.spent == pytest.approx(0.25) and b.calls == 1
    with pytest.raises(gemini.BudgetExceeded, match="stopped"):
        g.generate("y")


def test_errors_never_hold_the_key_or_an_address_query():
    leaky = f"bad request https://generativelanguage.googleapis.com/v1/x?key={KEY}&alt=json and {KEY}"
    g = client(lambda r: httpx.Response(400, text=leaky))
    with pytest.raises(gemini.GeminiError) as e:
        g.generate("x")
    assert KEY not in str(e.value) and "?key" not in str(e.value) and "alt=json" not in str(e.value)

    def boom(request):
        raise httpx.ConnectError(f"cannot connect to {request.url}?key={KEY}")

    with pytest.raises(gemini.GeminiError) as e2:
        client(boom).generate("x")
    assert KEY not in str(e2.value) and "?key" not in str(e2.value)


def test_json_helper_accepts_a_fenced_block_and_rejects_text():
    assert gemini.Reply("```json\n[1, 2]\n```", 0).json() == [1, 2]
    with pytest.raises(gemini.GeminiError):
        gemini.Reply("not json", 0).json()


def test_an_empty_answer_is_a_clear_error():
    g = client(lambda r: httpx.Response(200, json={"candidates": []}))
    with pytest.raises(gemini.GeminiError, match="no text"):
        g.generate("x")
