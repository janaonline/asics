"""Which questions need a benchmark from other cities (the AI cannot supply it).

Read from the scoring templates themselves: a question whose sheet has an input column that asks for a benchmark
(SheetSpec.needs_benchmark). Step 3 never asks the model about such a question; in draft mode Step 2 leaves it
blank too ("Left for a person", benchmark) instead of drafting a 0. Nothing here names a question.
"""

from functools import lru_cache
from pathlib import Path

REASON = (
    "its score needs a benchmark from other cities, which the AI cannot supply. "
    "Left for a person (benchmark)."
)


@lru_cache(maxsize=8)
def _codes(paths: tuple, stamps: tuple) -> frozenset:
    from openpyxl import load_workbook

    from asics_agent.scoring.template_import import read_structures

    found = set()
    for path in paths:
        try:
            specs = read_structures(load_workbook(path))
        except Exception:
            continue
        found |= {code for code, spec in specs.items() if spec.needs_benchmark}
    return frozenset(found)


def benchmark_codes(settings) -> frozenset:
    """The question codes ("SC 2") whose template asks for a benchmark, from the category's scoring templates."""
    paths = tuple(str(p) for p in getattr(settings, "scoring_templates", ()) if Path(p).exists())
    stamps = tuple(Path(p).stat().st_mtime_ns for p in paths)
    return _codes(paths, stamps)
