"""Text from Excel (.xlsx), CSV and Word (.docx) files, with openpyxl and the standard library only.

The fetch chain used to refuse these ("Unsupported content type"). `office_to_text` reads them so the
crawler and Step 1 can keep them as ordinary copies: a sheet becomes "[sheet NAME]" followed by one tab-
separated line per row; a CSV becomes the same under "[sheet CSV]"; a Word file becomes its paragraphs and
tables. Old binary formats (.xls, .doc) and archives are not read here: they are "not read: needs human
read". No network, no model.
"""

import csv
import io
import re
import zipfile
from xml.etree import ElementTree

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CSV_TYPES = ("text/csv", "application/csv")
MAX_ROWS = 20000  # a larger sheet is cut here; the copy says so
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def office_kind(url: str, content_type: str = "", head: bytes = b"") -> str:
    """ "xlsx", "csv", "docx" or "" for a reply the readers here handle."""
    path = url.lower().split("?")[0]
    ct = (content_type or "").lower()
    zipped = head[:2] == b"PK"
    if path.endswith((".xlsx", ".xlsm")) or ct == XLSX or ("spreadsheetml" in ct and zipped):
        return "xlsx"
    if path.endswith(".docx") or ct == DOCX or ("wordprocessingml" in ct and zipped):
        return "docx"
    if path.endswith(".csv") or ct in CSV_TYPES:
        return "csv"
    return ""


def _clean(value) -> str:
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip()


def xlsx_to_text(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= MAX_ROWS:
                rows.append(f"(cut after {MAX_ROWS} rows)")
                break
            cells = [_clean(c) for c in row]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.append("\t".join(cells))
        if rows:
            parts.append(f"[sheet {ws.title}]\n" + "\n".join(rows))
    return "\n\n".join(parts)


def csv_to_text(data: bytes) -> str:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i >= MAX_ROWS:
            rows.append(f"(cut after {MAX_ROWS} rows)")
            break
        cells = [_clean(c) for c in row]
        if any(cells):
            rows.append("\t".join(cells))
    return "[sheet CSV]\n" + "\n".join(rows) if rows else ""


def docx_to_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    body = root.find(f"{_W}body")
    out: list[str] = []

    def para(p) -> str:
        return _clean("".join(t.text or "" for t in p.iter(f"{_W}t")))

    for el in body if body is not None else []:
        if el.tag == f"{_W}p":
            if text := para(el):
                out.append(text)
        elif el.tag == f"{_W}tbl":
            for tr in el.iter(f"{_W}tr"):
                cells = [
                    _clean(" ".join(para(p) for p in tc.iter(f"{_W}p")))
                    for tc in tr.iter(f"{_W}tc")
                ]
                if any(cells):
                    out.append("\t".join(cells))
    return "\n".join(out)


def office_to_text(kind: str, data: bytes) -> str:
    """The text of a file of kind "xlsx", "csv" or "docx". Raises on a damaged file."""
    return {"xlsx": xlsx_to_text, "csv": csv_to_text, "docx": docx_to_text}[kind](data)
