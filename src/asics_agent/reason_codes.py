"""Why a score was left blank: one of eight fixed reasons (Master Fix List S3-03 and S2-09).

A blank score is never unexplained. Every place that leaves a score blank (Step 2, Step 3) picks ONE of
these labels; the Needs Attention sheet and the Step 3 report count them, and a blank without a label is
sent to the "final check" (`FINAL_CHECK`) so a person looks at it.

`PENDING_RULING` is reserved for the rulings file that the programme team builds after the joint session.
Nothing in the code uses it yet: a placeholder methodology, a missing Max Score, or a source that is a Bill, a
draft or dated after the cut-off all map to LEFT_FOR_PERSON until that file exists.
"""

import re

SEARCH_INCOMPLETE = "Search incomplete"
KEY_SOURCE_INACCESSIBLE = "Key source inaccessible"
PENDING_RULING = "Pending ruling"
LEFT_FOR_PERSON = "Left for a person"
SCALE_MISMATCH = "Scale mismatch"
NOT_IN_SHEET = "Not in the Citation Sheet"
DOES_NOT_DECIDE = "In the sheet but does not decide the answer"
NOT_PUBLISHED = "Not published by the government"

REASON_CODES = (
    SEARCH_INCOMPLETE,
    KEY_SOURCE_INACCESSIBLE,
    PENDING_RULING,
    LEFT_FOR_PERSON,
    SCALE_MISMATCH,
    NOT_IN_SHEET,
    DOES_NOT_DECIDE,
    NOT_PUBLISHED,
)

# A blank with none of the above: what the Needs Attention sheet calls it
FINAL_CHECK = "Final check (no reason given)"

# Step 3 comments keep their format ("AI: left for a person. <why>", or the AI's comment, "Quote: ..." and
# notes); the code is appended on a line of its own: "[Reason: Scale mismatch]". On its own line so the
# readers of the quote line (scoring/compare.py) are not disturbed.
_TAG = "[Reason: "


def tag(code: str) -> str:
    """The line appended to a Step 3 comment: '[Reason: Scale mismatch]'."""
    return f"{_TAG}{code}]" if code else ""


def parse_tag(text: str) -> str:
    """The reason code written by `tag` in a comment, or '' (older comments have none)."""
    if _TAG not in (text or ""):
        return ""
    found = text.split(_TAG, 1)[1].split("]", 1)[0].strip()
    return found if found in REASON_CODES else ""


def step2_reason(
    *,
    status: str,
    score,
    draft: dict,
    scale_note: str = "",
    answer_class: str = "",
    max_score=None,
) -> str:
    """The reason for a blank Step 2 score ('' when the score is not blank, or the cause is unknown).

    `draft` is the section agent's draft (flags set in agents/sections/base.py)."""
    if score is not None:
        return ""
    if scale_note:  # "scale mismatch: ..." (levels above the Max Score) or "Score not allowed: ..."
        return (
            SCALE_MISMATCH if scale_note.lower().startswith("scale mismatch") else LEFT_FOR_PERSON
        )
    if draft.get("source_hold") or draft.get("zero_state") in ("unreadable", "blocked_by_scan"):
        return KEY_SOURCE_INACCESSIBLE
    if draft.get("pending_fetch") or draft.get("blocked") or draft.get("benchmark"):
        return LEFT_FOR_PERSON  # PENDING_RULING is reserved for the rulings file
    if draft.get("zero_state") == "missing":
        return SEARCH_INCOMPLETE
    if answer_class == "R":
        return NOT_PUBLISHED
    if status == "Human Verification Required":
        return LEFT_FOR_PERSON
    if status == "Insufficient Evidence":
        return NOT_IN_SHEET
    if status == "Partially Answered" or status.startswith("Answered"):
        return DOES_NOT_DECIDE if max_score is not None else LEFT_FOR_PERSON
    return ""


# Step 3: the cause a row was left for a person (scoring/ai.py REASONS keys, scoring/template_scoring.py
# NOT_SCORED_REASONS keys) and the reason it is recorded under.
CODE_FOR_KIND = {
    "no_evidence": NOT_IN_SHEET,
    "no_answer": LEFT_FOR_PERSON,
    "mismatch": LEFT_FOR_PERSON,
    "citation_changed": KEY_SOURCE_INACCESSIBLE,
    "check_failed": LEFT_FOR_PERSON,
    "undecided": DOES_NOT_DECIDE,
    "cutoff": LEFT_FOR_PERSON,  # a Bill, a draft or a later date: PENDING_RULING is reserved
    "off_level": LEFT_FOR_PERSON,
    "scale_mismatch": SCALE_MISMATCH,
    "years": SEARCH_INCOMPLETE,
    "template_problem": LEFT_FOR_PERSON,
    "failed": LEFT_FOR_PERSON,
    "zero_gate": SEARCH_INCOMPLETE,
    # rows the AI is never asked about (template_scoring.NOT_SCORED_REASONS)
    "no_max": LEFT_FOR_PERSON,
    "benchmark": LEFT_FOR_PERSON,
}


def for_kind(kind: str, detail: str = "") -> str:
    """The reason code for a Step 3 cause ('' when the cause has none: a row for the final check)."""
    if kind == "zero_gate" and re.search(
        r"did not open|unreadable|could not be opened", detail or "", re.I
    ):
        return KEY_SOURCE_INACCESSIBLE
    return CODE_FOR_KIND.get(kind, "")


def tag_comment(text, code: str):
    """`text` with the reason appended once; unchanged when it has none, has the tag already, or is not text."""
    if not code or not isinstance(text, str) or not text.strip() or _TAG in text:
        return text
    return text.rstrip() + "\n" + tag(code)


def reason_summary(counts) -> list[str]:
    """One plain line per reason with its count (the order of REASON_CODES, then the final check)."""
    return [
        f"Blank scores, {code}: {counts[code]}."
        for code in (*REASON_CODES, FINAL_CHECK)
        if counts.get(code)
    ]
