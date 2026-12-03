"""How a saved question id relates to the question bank in use now.

Old answers files and scoring workbooks may name questions the bank no longer has ("retired
questions"), or use an id that now means a different question. They are shown with a plain note,
never as an error: `BankContext.flag` says which case a row is in.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from asics_agent.bank_version import content_hash
from asics_agent.models import Question
from asics_agent.question_bank import load_question_bank
from asics_agent.scoring.template_import import normalise_code

RETIRED = "retired question"
NOT_IN_BANK = "question not in this bank version"
CHANGED = "question changed since this was written"
# What a question says, for "did it change?": field name -> how the team calls it
CONTENT_FIELDS = {
    "text": "question wording",
    "tag": "tag (MQ/SQ)",
    "max_score": "Max Score",
    "assessment_level": "assessment level",
    "unit": "unit of assessment",
    "applicability": "applicability",
    "methodology": "methodology",
    "evidence_requirement": "evidence required",
}
# A change in one of these alters how an answer is scored; the others change the wording or who it
# applies to. (Both make a saved score "question changed": it was made under the earlier text.)
SUBSTANTIVE = ("tag", "max_score", "assessment_level", "methodology")


@dataclass
class BankContext:
    bank: dict[str, Question]  # the bank in use, by normalised code
    retired: dict[str, Question] = field(default_factory=dict)  # codes only earlier banks had
    raw_to_code: dict[str, str] = field(default_factory=dict)  # a bank's own id -> normalised
    old_raw_to_code: dict[str, str] = field(default_factory=dict)  # same, earlier banks only
    # code -> the fields that differ between ANY earlier bank that had the code and the bank in use
    changed: dict[str, list[str]] = field(default_factory=dict)
    # the earlier banks by the first 8 characters of their content hash (the "#xxxxxxxx" of a bank version)
    archives: dict[str, dict[str, Question]] = field(default_factory=dict)

    def changed_for(self, recorded: str | None) -> dict[str, list[str]]:
        """What changed since the bank a file says it was made with (its version "...#9d2acfb3", or the
        hash itself); when that bank is not archived, what changed since any earlier bank."""
        key = (recorded or "").split("#")[-1][:8]
        old = self.archives.get(key)
        if old is None:
            return self.changed
        return {
            code: fields
            for code, q in self.bank.items()
            if code in old and (fields := changed_fields(old[code], q))
        }

    def code_for_raw(self, raw: str) -> tuple[str | None, bool]:
        """(normalised code, found in the bank in use) for an id as a saved file spells it."""
        if raw in self.raw_to_code:
            return self.raw_to_code[raw], True
        if raw in self.old_raw_to_code:  # an earlier bank's own spelling ("DPG d")
            return self.old_raw_to_code[raw], False
        norm = normalise_code(raw)
        return (norm, norm in self.bank) if norm else (None, False)

    def flag(self, raw_id: str, question_text: str = "") -> str:
        """ "" when the row is about a question the bank still asks; else a short plain note."""
        from asics_agent.scoring.ai import same_question

        code, _ = self.code_for_raw(str(raw_id))
        if code is None:
            return NOT_IN_BANK
        if code not in self.bank:
            return RETIRED if code in self.retired else NOT_IN_BANK
        if question_text and not same_question(question_text, self.bank[code].text):
            return CHANGED
        return ""


def _same(field_name: str, a, b) -> bool:
    if field_name == "max_score":
        return (a in (None, "") and b in (None, "")) or (
            a not in (None, "") and b not in (None, "") and float(a) == float(b)
        )
    return (
        re.sub(r"\s+", " ", str(a or "")).strip().casefold()
        == re.sub(r"\s+", " ", str(b or "")).strip().casefold()
    )


def changed_fields(old: Question, new: Question) -> list[str]:
    """The names (CONTENT_FIELDS) of what differs between two versions of one question."""
    return [
        label
        for f, label in CONTENT_FIELDS.items()
        if not _same(f, getattr(old, f), getattr(new, f))
    ]


def is_substantive(fields: list[str]) -> bool:
    return any(CONTENT_FIELDS[f] in fields for f in SUBSTANTIVE)


def _archive_order(path: Path):
    """Older banks first: a folder named with a date sorts by that date, a bank filed directly in archive/
    is older than any of them."""
    folder = path.parent.name
    return (folder if re.fullmatch(r"\d{4}-\d{2}-\d{2}", folder) else "0000", path.name)


def archived_banks(bank_file: Path):
    """(path, questions) of every earlier bank kept in the bank folder's archive/."""
    # banks are archived in a folder named with the date of the update (archive/2026-11-26/), and
    # older ones sit directly in archive/
    for path in sorted((Path(bank_file).parent / "archive").rglob("*.xlsx"), key=_archive_order):
        questions, _ = load_question_bank(path)
        yield path, questions


def build_context(bank: dict[str, Question], bank_file: Path) -> BankContext:
    ctx = BankContext(bank, raw_to_code={q.raw_id: q.id for q in bank.values()})
    current_raw = set(ctx.raw_to_code)
    for _, questions in archived_banks(bank_file):
        ctx.archives[content_hash(questions)[:8]] = questions
        for q in questions.values():
            if q.id not in bank:
                ctx.retired.setdefault(q.id, q)
            if q.raw_id not in current_raw:
                ctx.old_raw_to_code.setdefault(q.raw_id, q.id)
    for old in ctx.archives.values():
        for code, q in bank.items():
            if code in old:
                for label in changed_fields(old[code], q):
                    if label not in ctx.changed.setdefault(code, []):
                        ctx.changed[code].append(label)
    ctx.changed = {c: f for c, f in ctx.changed.items() if f}
    return ctx


@lru_cache
def _context_for(settings) -> BankContext:
    from asics_agent.categories import load_bank

    return build_context(load_bank(settings)[0], settings.question_bank)


def context_for(settings) -> BankContext:
    """The context for a category's settings (cached; settings objects are hashable)."""
    return _context_for(settings)
