"""A control character in scraped text (an old Kannada font leaves 0x02 in a link text) must never lose a workbook:
openpyxl refuses such a cell. The cell writers take out only what XML forbids and keep all normal text, Kannada included."""

import io

import pytest
from openpyxl import Workbook, load_workbook

from asics_agent import cell_text
from asics_agent.categories import load_bank
from asics_agent.config import get_settings
from asics_agent.crawl.state import CrawlState, Page
from asics_agent.models import Issue, Parastatal, Source
from asics_agent.sources_workbook import write_sources_workbook

# the real text of the crashed run: legacy-font Kannada with 0x02 inside
BAD = "ಬೆ.ಮ.ನ.ಸಾ.ಸಂಸ್ಥೆಗೆ ಅವಶ್ಯಕವಿರುವ ತೋರಿಸ0Áಗಿರುವ ePಡಿoಛಿu\x02ಡಿeme ಟೆಂಡರ್\x0b ಭಾಗವಹಿಸ\x1fಬಹುದಾ\x00"
GOOD = "ಬೆ.ಮ.ನ.ಸಾ.ಸಂಸ್ಥೆಗೆ ಅವಶ್ಯಕವಿರುವ ತೋರಿಸ0Áಗಿರುವ ePಡಿoಛಿuಡಿeme ಟೆಂಡರ್ ಭಾಗವಹಿಸಬಹುದಾ"
JOINERS = "ಕ್ರಿ\u200cಯೆ ಅ\u200dಆ\tx\ny\r"  # ZWNJ, ZWJ, tab, new line, carriage return are normal text


def test_clean_text_removes_only_what_xml_forbids():
    assert cell_text.clean_text(BAD) == GOOD
    assert cell_text.clean_text(JOINERS) == JOINERS
    assert cell_text.clean_text("a\ud800b\ufffe") == "ab"
    assert cell_text.clean_text(5) == 5 and cell_text.clean_text(None) is None


def test_any_openpyxl_cell_in_the_program_takes_a_bad_string_and_keeps_kannada():
    wb = Workbook()
    ws = wb.active
    ws.append([BAD, JOINERS])  # not through our writers at all
    ws["C1"] = BAD
    buf = io.BytesIO()
    wb.save(buf)
    got = load_workbook(io.BytesIO(buf.getvalue())).active
    assert got["A1"].value == GOOD and got["C1"].value == GOOD
    assert got["B1"].value.strip() == JOINERS.strip() and "\u200c" in got["B1"].value and "\u200d" in got["B1"].value


@pytest.fixture
def written(tmp_path):
    settings = get_settings()
    bank, _ = load_bank(settings)
    code = next(c for c, q in bank.items() if not getattr(q, "is_rollup", False))
    q = bank[code].model_copy(update={"text": BAD})
    agency = Parastatal(id="AAA", name=BAD, type="water_supply_entity", official_website="https://www.sample.in/", notes=BAD)
    source = Source(
        citation_id="AAA-01", parastatal_id="AAA", title=BAD, url="https://x.gov.in/1", useful_for=BAD, notes=BAD,
        verification_status="Verified", use_for_answers=True, question_ids=[bank[code].id],
    )  # fmt: skip
    # the Site Pages sheet reads the crawl files of the folder: one page whose link text is the real bad string
    crawl = tmp_path / "crawl"
    crawl.mkdir()
    db = CrawlState(crawl / "AAA.db")
    db.add(Page(key="k1", url="https://x.gov.in/t.pdf", host="x.gov.in", depth=2, status="queued", kind="doc", anchor=BAD, title="", detail=BAD, seq=1))
    db.close()
    issues = [Issue(phase="links", severity="warning", ref="AAA", message=BAD, audience="team"), Issue(phase="x", severity="error", ref=BAD, message=BAD)]
    path = write_sources_workbook(tmp_path / "ASICS_Test_Sources.xlsx", "Sample City", [agency], [source], {bank[code].id: q}, {"AAA": [bank[code].id]}, issues)
    return load_workbook(path)


@pytest.mark.parametrize("sheet", ["Parastatals", "Citation Sheet", "Site Pages", "Needs Attention", "Technical Log", "Coverage"])
def test_each_sheet_type_is_written_with_the_bad_text_cleaned_and_the_kannada_kept(written, sheet):
    ws = written[sheet]
    values = [str(c.value) for row in ws.iter_rows() for c in row if c.value]
    assert any(GOOD in v for v in values), f"{sheet}: the cleaned Kannada text is missing"
    assert not any(cell_text._BAD.search(v) for v in values)


def test_the_site_pages_title_column_held_the_link_text_and_the_url_is_the_pdf_address(written):
    ws = written["Site Pages"]
    head = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    d = dict(zip(head, row, strict=False))
    assert d["URL"] == "https://x.gov.in/t.pdf" and d["Title"] == GOOD


def test_the_decision_columns_and_the_old_sheet_still_write(tmp_path):
    db = CrawlState(tmp_path / "x.db")
    db.add(Page(key="k", url="https://x.gov.in/a", host="x.gov.in", depth=1, status="done", kind="page", title=BAD, seq=1))
    from asics_agent.crawl import run

    assert run.site_page_rows(db)[0][1] == BAD  # the crawl file keeps what it read; only the workbook cell is cleaned
