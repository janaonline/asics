"""A small Google Gemini client (plain HTTPS through httpx; no new package), for the link-choosing experiments.

* The key is read only from the environment variable GEMINI_API_KEY. It is never printed, logged, written to a file
  or put in an address (it goes in a request header), and every error message is scrubbed of it and of the query part
  of any address.
* Every call is counted in the usage meter (usage.METER) under the agent name you give, priced from usage.PRICES.
* A `Budget` stops the work: before each call it refuses when the money already spent has reached the cap, and after
  each call it records what was spent. Nothing here runs unless a caller asks; tests use a fake transport.

The endpoint form and the `x-goog-api-key` header are the documented generateContent ones as I know them; they were not
on the pages read when this was written (see the build report), so they are NOT verified against Google's reference.
"""

import json
import os
import re
import threading
from dataclasses import dataclass, field

import httpx

from asics_agent.usage import METER, ModelUsage

DEFAULT_MODEL = "gemini-3.1-flash-lite"
KEY_ENV = "GEMINI_API_KEY"
BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_URL_QUERY = re.compile(r"(https?://[^\s'\"<>?]+)\?[^\s'\"<>]*")


class GeminiError(RuntimeError):
    """A failed call. The message is plain language and holds no key and no address query."""


class GeminiKeyMissing(GeminiError):
    pass


class BudgetExceeded(GeminiError):
    pass


def scrub(text: str, key: str = "") -> str:
    """Remove the key and the query part of every address from a message."""
    out = _URL_QUERY.sub(r"\1", str(text))
    if key:
        out = out.replace(key, "[key]")
    return re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[key]", out)


@dataclass
class Budget:
    """A money cap for one piece of work (US dollars)."""

    max_usd: float
    spent: float = 0.0
    calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def check(self) -> None:
        with self._lock:
            if self.spent >= self.max_usd:
                raise BudgetExceeded(
                    f"the budget of ${self.max_usd:.2f} is spent (${self.spent:.4f} in {self.calls} calls); stopped"
                )

    def add(self, usd: float) -> None:
        with self._lock:
            self.spent += usd
            self.calls += 1


@dataclass
class Reply:
    text: str
    usd: float
    usage: dict = field(default_factory=dict)

    def json(self):
        """The reply parsed as JSON (a fenced block is accepted). GeminiError when it is not JSON."""
        t = self.text.strip()
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
        try:
            return json.loads(t)
        except ValueError as e:
            raise GeminiError(f"the model's answer was not valid JSON ({e})") from None


def cost_of(model: str, usage: dict) -> float:
    return ModelUsage(
        input=max(int(usage.get("input_tokens") or 0) - int((usage.get("input_token_details") or {}).get("cache_read") or 0), 0),
        cache_read=int((usage.get("input_token_details") or {}).get("cache_read") or 0),
        output=int(usage.get("output_tokens") or 0),
    ).cost(model) or 0.0


class Gemini:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        budget: Budget | None = None,
        agent: str = "link-decider",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 120.0,
        env: dict | None = None,
    ):
        key = (env if env is not None else os.environ).get(KEY_ENV, "").strip()
        if not key:
            raise GeminiKeyMissing(
                f"{KEY_ENV} is not set. Set it in the shell environment (not in a file), then run again."
            )
        self._key = key
        self.model, self.budget, self.agent = model, budget, agent
        self._http = httpx.Client(timeout=timeout, transport=transport)

    def generate(self, prompt: str, *, system: str = "", json_output: bool = True, max_output_tokens: int = 8192) -> Reply:
        if self.budget is not None:
            self.budget.check()
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_output_tokens, "temperature": 0.0},
        }
        if json_output:
            body["generationConfig"]["responseMimeType"] = "application/json"
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        try:
            r = self._http.post(
                f"{BASE}/{self.model}:generateContent",
                json=body,
                headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
            )
        except httpx.HTTPError as e:
            raise GeminiError(scrub(f"the call did not reach Gemini: {type(e).__name__}: {e}", self._key)) from None
        if r.status_code != 200:
            raise GeminiError(scrub(f"Gemini answered {r.status_code}: {r.text[:300]}", self._key))
        try:
            data = r.json()
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise GeminiError("Gemini's answer had no text (blocked or empty)") from None
        meta = data.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(meta.get("promptTokenCount") or 0),
            "output_tokens": int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0),
            "input_token_details": {"cache_read": int(meta.get("cachedContentTokenCount") or 0)},
        }
        METER.record(self.model, self.agent, usage)
        usd = cost_of(self.model, usage)
        if self.budget is not None:
            self.budget.add(usd)
        return Reply(text=text, usd=usd, usage=usage)

    def __repr__(self) -> str:  # never shows the key
        return f"Gemini(model={self.model!r})"
