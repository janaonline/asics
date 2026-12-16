"""A FREE, rough comparison of an AI answer with a person's answer (the Eval page, section 2).

No model and no network: it compares FACTS, not prose, with plain text rules (standard library only).
Facts = numbers, years and dates, section/rule/clause references and named Acts or Rules. The result is a
"rough match, for the reviewer to check". It is NOT an accuracy number: a person's comment says why a score
was given, the AI's answer says what it found, so they are written differently. "Can't compare" is shown
beside every match rate and is never counted as a match.

A model-based judge could be added later as an optional, paid step. It is not built.
"""

import re

MATCH, PARTLY, DIFFERS, CANT = "Rough match", "Partly", "Differs", "Can't compare"
FLAGS = (MATCH, PARTLY, DIFFERS, CANT)

_REF = re.compile(
    r"\b(?:section|sections|sec\.?|s\.|rule|rules|regulation|regulations|clause|article|chapter|schedule)\s*"
    r"(\d+[a-z]?(?:\s*\(\w+\))*|[ivxlc]+\b)",
    re.I,
)
_YEAR = re.compile(r"\b((?:19|20)\d{2})(?:\s*[-–/]\s*(\d{2,4}))?\b")
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?:\s*%)?")
_ACT = re.compile(
    r"((?:[A-Z][\w&.'-]*\s+){0,6}(?:Act|Rules|Regulations|Bye-?laws|Order)\b(?:,?\s*(?:19|20)\d{2})?)"
)
_ABSENT = re.compile(
    r"\b(?:no|not|nil|none|absent|neither|cannot|can't|unable|missing|n/?a|unavailable)\b|not\s+(?:found|available|published|public)",
    re.I,
)
_WORD = re.compile(r"[a-z]{4,}")
_STOP = frozenset(
    "that this with from have been which their there were will shall would should about also into than "
    "under over only each such these those when what where does board agency parastatal".split()
)


def facts(text: str) -> dict[str, set[str]]:
    """The facts in a text: {"numbers", "years", "refs", "acts"} (sets of lower-case strings)."""
    text = text or ""
    refs = {re.sub(r"\s+", "", m.group(1)).lower() for m in _REF.finditer(text)}
    years: set[str] = set()
    for m in _YEAR.finditer(text):
        years.add(m.group(1))
        if m.group(2):  # a financial year "2022-23" is its own fact
            years.add(f"{m.group(1)}-{m.group(2)[-2:]}")
    rest = _REF.sub(" ", text)
    rest = _YEAR.sub(" ", rest)
    numbers = {
        n.replace(",", "").replace("%", "").strip().rstrip(".")
        for n in _NUM.findall(rest)
        if n.strip()
    }
    numbers = {n.lstrip("0") or "0" for n in numbers if n not in ("", ".")}
    acts = {re.sub(r"[\s,]+", " ", m.group(1)).strip().lower() for m in _ACT.finditer(text)}
    return {"numbers": numbers, "years": years, "refs": refs, "acts": acts}


def _absent(text: str) -> bool:
    return bool(_ABSENT.search((text or "")[:250]))


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def compare(human: str, ai: str) -> tuple[str, str]:
    """(flag, reason) for one question. Flag is one of FLAGS."""
    if not (human or "").strip():
        return CANT, "no human answer on file"
    if not (ai or "").strip():
        return CANT, "no AI answer"
    hf, af = facts(human), facts(ai)
    shared = sum(len(hf[k] & af[k]) for k in hf)
    conflict = [k for k in ("numbers", "years") if hf[k] and af[k] and not (hf[k] & af[k])]
    smaller = min(sum(map(len, hf.values())), sum(map(len, af.values())))
    if shared:
        if conflict:
            return PARTLY, f"{shared} fact(s) agree; the {', '.join(conflict)} differ"
        if shared >= 2 or (smaller and shared / smaller >= 0.5):
            return MATCH, f"{shared} shared fact(s)"
        return PARTLY, "1 shared fact, little else to check"
    if conflict:
        return DIFFERS, f"different {', '.join(conflict)}"
    if smaller and (hf["acts"] or hf["refs"]) and (af["acts"] or af["refs"]):
        return DIFFERS, "a different Act or provision is named"
    ha, aa = _absent(human), _absent(ai)
    if ha != aa:
        return DIFFERS, "one says the document or provision is missing, the other does not"
    hw, aw = _words(human), _words(ai)
    if hw and aw and len(hw & aw) / len(hw | aw) >= 0.3:
        return PARTLY, "similar wording, no shared fact"
    return CANT, "no fact in common to compare"


def tally(flags: list[str]) -> dict[str, int]:
    out = {f: 0 for f in FLAGS}
    for f in flags:
        out[f] = out.get(f, 0) + 1
    out["comparable"] = out[MATCH] + out[PARTLY] + out[DIFFERS]
    return out
