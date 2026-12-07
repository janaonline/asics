"""Tables for the portal that Arrow can always show.

Streamlit turns a table into an Arrow table. A column of Python objects that mixes numbers with empty text ("")
or words with numbers cannot be converted ("Expected bytes, got a 'float' object"), and Streamlit logs a warning.
`arrow_safe` fixes the columns, and only those:

  * numbers and blanks   -> a real numeric column, the blanks real empty values (NaN), so sorting still works
  * words and blanks     -> a text column, the blanks real empty values (None)
  * words AND numbers    -> a text column (the only case where a number becomes text), blanks as ""

Columns that are already numeric, text or boolean are left as they are. Nothing else about the table changes.
"""

import numbers

import pandas as pd


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, float) and v != v)


def _is_number(v) -> bool:
    return isinstance(v, numbers.Number) and not isinstance(v, bool)


def arrow_safe(frame: pd.DataFrame) -> pd.DataFrame:
    """A copy of `frame` whose mixed object columns are fixed as described in the module note."""
    out = frame.copy()
    for col in out.columns:
        series = out[col]
        if series.dtype != object:
            continue
        values = [v for v in series if not _blank(v)]
        numeric = [_is_number(v) for v in values]
        if not values:
            out[col] = pd.Series([None] * len(series), index=series.index, dtype=object)
        elif all(numeric):
            out[col] = pd.to_numeric(
                series.map(lambda v: None if _blank(v) else v), errors="coerce"
            )
        elif not any(numeric):
            out[col] = series.map(lambda v: None if _blank(v) else str(v)).astype(object)
        else:
            out[col] = series.map(lambda v: "" if _blank(v) else str(v)).astype(object)
    return out
