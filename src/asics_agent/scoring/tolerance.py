"""One tolerance for every "do these numbers add up / agree" check.

The team treats DPG 7's 9.99 (three sub-questions of 3.33) as 10, so a sum or a comparison of scores is
equal when the two numbers differ by no more than SUM_TOLERANCE. Used by the sum checks of the question bank
(skeleton.py), the totals of a question made of parts (score_levels.py), the consistency checks of the answers
(final_qa.py) and the people-versus-AI match (compare.py, the eval report).
"""

SUM_TOLERANCE = 0.02


def close(a: float, b: float, tolerance: float = SUM_TOLERANCE) -> bool:
    """True when `a` and `b` differ by no more than the tolerance (a tiny allowance for float rounding)."""
    return abs(float(a) - float(b)) <= tolerance + 1e-9
