"""Text that is safe to put in a workbook cell.

A page title or link text scraped from a site can hold control characters (old Kannada fonts leave them in, for example the
character 0x02). openpyxl refuses such a cell (IllegalCharacterError) and the whole workbook is lost. `clean_text` takes
out only what XML 1.0 forbids: the control characters 0x00-0x08, 0x0B, 0x0C and 0x0E-0x1F, lone surrogates and 0xFFFE/0xFFFF.
Tab, new line and carriage return stay, and so does every letter, including Kannada and the joiners (ZWJ, ZWNJ) it needs.

`install()` makes every cell openpyxl writes in this program go through `clean_text`, whichever module writes it.
"""

import re

_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def clean_text(value):
    """`value` without the characters a workbook cannot hold; anything that is not a string comes back unchanged."""
    return _BAD.sub("", value) if isinstance(value, str) else value


def install() -> None:
    """Wrap openpyxl's cell check once (safe to call again)."""
    from openpyxl.cell.cell import Cell

    if getattr(Cell.check_string, "_asics_clean", False):
        return
    original = Cell.check_string

    def check_string(self, value):
        return original(self, clean_text(value))

    check_string._asics_clean = True  # type: ignore[attr-defined]
    Cell.check_string = check_string  # type: ignore[method-assign]
