"""A client for the Gemini Decisions API (plain HTTPS through httpx, like gemini.py; gemini.py itself is not changed).

A decision call does not write text. It is given an input (the text of one page) and yes/no questions, and returns for
each question the probability of "yes" and a confidence. Nothing here runs unless a caller asks; tests use a fake transport.

What this module relies on, and where it was read (details and what is NOT verified: docs/DECISIONS_API_FACTS.md):
* POST https://generativelanguage.googleapis.com/v1beta/decisions, header `x-goog-api-key`, JSON body with `model`,
  `input` (a string or a list of blocks) and `questions` ({key: {"type": "noul", "instructions": ..., "criteria": {...}}}).
  Question keys match ^[A-Za-z0-9_-]{1,64}$; 1 to 1,000 questions per call; 262,144 input tokens (page and questions together).
* The reply has `answers` ({key: {"type": "noul", "noul": probability of yes, "confidence": ...}}) and `usage`
  (`total_input_tokens`, `total_output_tokens`, `input_tokens_by_modality`, `total_tokens`). A blocked input has no answers and a
  `prompt_feedback.block_reason`. For a yes/no question the confidence is max(p, 1 - p): it is not a second opinion.
* Only input tokens are billed; the price is in usage.PRICES (the rate itself is unverified).

The key is read only from the environment variable GEMINI_API_KEY. It is never printed, logged, written to a file or put
in an address, and every error message is scrubbed of it and of the query part of any address.
"""

import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from asics_agent.gemini import BudgetExceeded, GeminiError, GeminiKeyMissing, scrub
from asics_agent.usage import METER, PRICES, ModelUsage

DEFAULT_MODEL = "gemini-decision-2"
KEY_ENV = "GEMINI_API_KEY"
URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
AGENT = "decision-page"  # the name in the usage meter: "decision-page · gemini-decision-2"
INPUT_TOKEN_LIMIT = 262_144  # page text and all questions together
MAX_QUESTIONS = 1000
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3


class DecisionError(GeminiError):
    """A failed decision call. The message is plain language and holds no key and no address query."""


class InputTooLarge(DecisionError):
    """The page and the questions would not fit in one call; nothing was sent."""


class DecisionBlocked(DecisionError):
    """Google blocked the input (the reason is in the message); no answers."""


def price_per_million(model: str) -> float:
    price = next((p for m, p in PRICES.items() if model.startswith(m)), None)
    return price[0] if price else 0.0


def estimate_usd(model: str, input_tokens: int) -> float:
    return input_tokens * price_per_million(model) / 1_000_000


def question_key(code: str) -> str:
    """A question code such as "UPD 3a" as an API key: spaces and other characters become "_" ("UPD_3a"). Two codes that
    differ only by such characters would collide: `question_keys` refuses that."""
    key = re.sub(r"[^A-Za-z0-9_-]", "_", code.strip())[:64]
    if not KEY_PATTERN.match(key):
        raise DecisionError(f"the question code {code!r} cannot be made into a key of letters, digits, _ and -")
    return key


def question_keys(codes: list[str]) -> dict[str, str]:
    """{key: code} for a list of question codes; two codes with the same key are an error."""
    out: dict[str, str] = {}
    for code in codes:
        key = question_key(code)
        if key in out and out[key] != code:
            raise DecisionError(f"the question codes {out[key]!r} and {code!r} give the same key {key!r}")
        out[key] = code
    return out


def noul_question(instructions: str, true_description: str = "", false_description: str = "") -> dict:
    """A yes/no question. `criteria` is sent only when a description is given (it is optional for noul)."""
    q: dict = {"type": "noul", "instructions": instructions}
    criteria = {}
    if true_description:
        criteria["true_description"] = true_description
    if false_description:
        criteria["false_description"] = false_description
    if criteria:
        q["criteria"] = criteria
    return q


@dataclass(frozen=True)
class Answer:
    key: str
    p_yes: float  # the probability of "yes" (the field `noul` of the reply)
    confidence: float  # for a yes/no question max(p_yes, 1 - p_yes)

    def says_yes(self, p_min: float, c_min: float = 0.0) -> bool:
        """The keep rule: the probability and the confidence both reach their thresholds."""
        return self.p_yes >= p_min and self.confidence >= c_min


@dataclass
class Reply:
    answers: dict[str, Answer]
    usd: float
    input_tokens: int
    estimated: bool = False  # True when the reply carried no token count and the figure is our own estimate
    usage: dict = field(default_factory=dict)


class Spend:
    """A money cap for one piece of work (US dollars). Same idea as gemini.Budget, with a check BEFORE a call that
    counts what the call itself would cost (gemini.Budget only knows what is already spent)."""

    def __init__(self, max_usd: float):
        import threading

        self.max_usd, self.spent, self.calls = max_usd, 0.0, 0
        self._lock = threading.Lock()

    def reserve_check(self, est_usd: float) -> None:
        with self._lock:
            if self.spent + est_usd > self.max_usd:
                raise BudgetExceeded(
                    f"the budget of ${self.max_usd:.2f} would be passed (${self.spent:.4f} spent in {self.calls} calls, "
                    f"this call about ${est_usd:.4f}); stopped"
                )

    def add(self, usd: float) -> None:
        with self._lock:
            self.spent += usd
            self.calls += 1


def parse_reply(data: dict, keys: list[str]) -> dict[str, Answer]:
    """The answers of a reply, one per requested key. A missing key, another type or a number outside 0..1 is an error."""
    if (fb := data.get("prompt_feedback") or data.get("promptFeedback")) and not data.get("answers"):
        reason = (fb.get("block_reason") or fb.get("blockReason") or "unknown") if isinstance(fb, dict) else "unknown"
        raise DecisionBlocked(f"Google blocked the input (reason: {reason}); no answers")
    answers = data.get("answers")
    if not isinstance(answers, dict):
        raise DecisionError("the reply had no answers")
    out: dict[str, Answer] = {}
    for key in keys:
        a = answers.get(key)
        if not isinstance(a, dict) or a.get("type") != "noul":
            raise DecisionError(f"the reply had no yes/no answer for question {key!r}")
        try:
            p, c = float(a["noul"]), float(a["confidence"])
        except (KeyError, TypeError, ValueError):
            raise DecisionError(f"the answer for question {key!r} had no number for the probability or the confidence") from None
        if not (0.0 <= p <= 1.0 and 0.0 <= c <= 1.0):
            raise DecisionError(f"the answer for question {key!r} had a number outside 0 to 1")
        out[key] = Answer(key, p, c)
    return out


class GeminiDecisions:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        budget: Spend | None = None,
        agent: str = AGENT,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 180.0,
        env: dict | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        key = (env if env is not None else os.environ).get(KEY_ENV, "").strip()
        if not key:
            raise GeminiKeyMissing(f"{KEY_ENV} is not set. Set it in the shell environment (not in a file), then run again.")
        self._key = key
        self.model, self.budget, self.agent, self._sleep = model, budget, agent, sleep
        self._http = httpx.Client(timeout=timeout, transport=transport)

    def decide(self, input, questions: dict[str, dict], *, est_input_tokens: int = 0) -> Reply:
        """One call: `input` is the page text (a string) or a list of blocks; `questions` is {key: question}.
        `est_input_tokens` is our own count of the page plus the questions: it is checked against the 262,144 limit and the
        money cap before anything is sent, and stands in for the reply's own count if the reply has none."""
        if not 1 <= len(questions) <= MAX_QUESTIONS:
            raise DecisionError(f"a call takes 1 to {MAX_QUESTIONS} questions, not {len(questions)}")
        for key in questions:
            if not KEY_PATTERN.match(key):
                raise DecisionError(f"the question key {key!r} is not 1 to 64 letters, digits, _ or -")
        if est_input_tokens > INPUT_TOKEN_LIMIT:
            raise InputTooLarge(f"about {est_input_tokens:,} tokens is over the limit of {INPUT_TOKEN_LIMIT:,}; nothing was sent")
        if self.budget is not None:
            self.budget.reserve_check(estimate_usd(self.model, est_input_tokens))
        body = {"model": self.model, "input": input, "questions": questions}
        headers = {"x-goog-api-key": self._key, "Content-Type": "application/json"}
        data = self._post(body, headers)
        answers = parse_reply(data, list(questions))
        usage = data.get("usage") or {}
        reported = int(usage.get("total_input_tokens") or 0)
        tokens = reported or est_input_tokens
        METER.record(self.model, self.agent, {"input_tokens": tokens, "output_tokens": int(usage.get("total_output_tokens") or 0)})
        usd = ModelUsage(input=tokens, output=int(usage.get("total_output_tokens") or 0)).cost(self.model) or 0.0
        if self.budget is not None:
            self.budget.add(usd)
        return Reply(answers=answers, usd=usd, input_tokens=tokens, estimated=not reported, usage=usage)

    def _post(self, body: dict, headers: dict) -> dict:
        last = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                r = self._http.post(URL, json=body, headers=headers)
            except httpx.HTTPError as e:
                last = scrub(f"the call did not reach Gemini: {type(e).__name__}: {e}", self._key)
            else:
                if r.status_code == 200:
                    try:
                        data = r.json()
                    except ValueError:
                        raise DecisionError("the reply was not JSON") from None
                    if not isinstance(data, dict):
                        raise DecisionError("the reply was not a JSON object")
                    return data
                last = scrub(f"Gemini answered {r.status_code}: {r.text[:300]}", self._key)
                if r.status_code not in RETRY_STATUS:
                    raise DecisionError(last)
            if attempt < MAX_ATTEMPTS:
                self._sleep(2.0 * attempt)
        raise DecisionError(f"{last} (after {MAX_ATTEMPTS} tries)")

    def __repr__(self) -> str:  # never shows the key
        return f"GeminiDecisions(model={self.model!r})"
