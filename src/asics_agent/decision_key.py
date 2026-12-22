"""Where the Gemini key lives for the decision tool: in this program's memory, or in the GEMINI_API_KEY variable.

The portal has a hidden box (password style). What is typed there is kept in THIS process only, for the session:
never written to a file, never logged, never put in the environment (a child program, such as a browser the fetch chain
starts, would inherit it), never shown. The variable GEMINI_API_KEY in the terminal that started the app is the other source.
Everything that reports on the key reports only "set: yes/no" and where it comes from.
"""

import os
import threading

KEY_ENV = "GEMINI_API_KEY"
_lock = threading.Lock()
_key = ""


class _Secret:
    """Holds the value; its printed form never shows it."""

    __slots__ = ("_v",)

    def __init__(self, v: str):
        self._v = v

    def reveal(self) -> str:
        return self._v

    def __repr__(self) -> str:
        return "<key hidden>"

    __str__ = __repr__


_held: _Secret | None = None


def set_key(value: str) -> bool:
    """Keep the key for this session (memory only). Returns whether a key is now held. Blank forgets it."""
    global _held
    v = (value or "").strip()
    with _lock:
        _held = _Secret(v) if v else None
    return _held is not None


def clear() -> None:
    set_key("")


def get(env=None) -> str:
    """The key (memory first, then the variable), or "". Only the code that makes the call should use this."""
    with _lock:
        if _held is not None:
            return _held.reveal()
    env = os.environ if env is None else env
    return str(env.get(KEY_ENV, "")).strip()


def status(env=None) -> str:
    """'box' / 'terminal' / 'none' (never the key)."""
    with _lock:
        if _held is not None:
            return "box"
    env = os.environ if env is None else env
    return "terminal" if str(env.get(KEY_ENV, "")).strip() else "none"


def status_text(env=None) -> str:
    return {
        "box": "Gemini key set: yes (typed in the box, kept in memory until you close the app)",
        "terminal": f"Gemini key set: yes (from the {KEY_ENV} variable)",
        "none": "Gemini key set: no",
    }[status(env)]


def env_for_client(env=None) -> dict:
    """The mapping a GeminiDecisions client reads its key from: a private dict, never os.environ."""
    return {KEY_ENV: get(env)}
