"""Loading a source Excel: cells that only hold a hyperlink are empty, and rows are added below all data."""

import re
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from metadata_automation.excel_prep.preparer import prepare_workbook
from metadata_automation.excel_prep.report import Report
from metadata_automation.excel_prep.workbook import keyless_rows, last_data_row, load_source


@pytest.fixture
def linked(tmp_path):
    """A prefixes sheet with a link without text, a namespace with a stale link and one whose '#' Excel dropped."""
    wb = Workbook()
    ws = wb.active
    ws.title = "prefixes"
    ws.append(["prefix", "namespace"])
    ws.append(["dcat", "http://www.w3.org/ns/dcat#"])
    ws.append(["ex", None])
    ws.append(["hri", "http://data.example.org/p2/"])
    ws["B2"].hyperlink = "http://www.w3.org/ns/dcat"
    ws["B2"].value = "http://www.w3.org/ns/dcat#"
    ws["B3"].hyperlink = "http://example.org/stale#"
    ws["B4"].hyperlink = "http://data.example.org/p2/%3e"
    ws["B4"].value = "http://data.example.org/p2/"
    path = tmp_path / "linked.xlsx"
    wb.save(path)
    _drop_value(path, "B3")
    return path


def _drop_value(path, coordinate):
    """Remove a cell's value from the file but keep its hyperlink, as Excel does when the text is deleted.

    openpyxl gives the cell the link target as its value when the hyperlink is set, so it cannot write this itself.
    """
    with zipfile.ZipFile(path) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    sheet = "xl/worksheets/sheet1.xml"
    xml, count = re.subn(
        rf'<c r="{coordinate}"([^>]*?) t="\w+"([^>]*)>.*?</c>', rf'<c r="{coordinate}"\1\2/>', parts[sheet].decode()
    )
    assert count == 1
    parts[sheet] = xml.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def test_openpyxl_reads_a_link_without_text_as_its_target(linked):
    """The behaviour load_source corrects."""
    assert load_workbook(linked)["prefixes"]["B3"].value == "http://example.org/stale#"


def test_a_link_without_text_is_read_as_empty_and_reported(linked):
    report = Report()
    ws = load_source(linked, report)["prefixes"]

    assert ws["B3"].value is None
    assert ws["B3"].hyperlink is not None
    assert ws["B2"].value == "http://www.w3.org/ns/dcat#"
    assert [(f.cell.row, f.cell.column, f.message) for f in report.issues if "without text" in f.message] == [
        (3, "namespace", "hyperlink without text; read as empty")
    ]


def test_a_namespace_linking_elsewhere_is_reported(linked):
    report = Report()
    load_source(linked, report)
    stale = [(f.cell.row, f.message) for f in report.issues if "points to" in f.message]
    assert stale == [(4, "hyperlink points to 'http://data.example.org/p2/%3e', not to the namespace")]


def test_a_link_without_text_stays_empty_after_preparing(linked, tmp_path):
    out = tmp_path / "out.xlsx"
    prepare_workbook(linked, out)
    ws = load_workbook(out)["prefixes"]
    assert ws["B3"].value is None or ws["B3"].value == ws["B3"].hyperlink.target
    # read without openpyxl's substitution: the cell holds no value in the file
    raw = load_workbook(out, read_only=True)["prefixes"]
    assert [row[1] for row in raw.iter_rows(min_row=3, max_row=3, values_only=True)] == [None]


def test_last_data_row_and_keyless_rows():
    ws = Workbook().active
    ws.append(["prefix", "namespace"])
    ws.append(["a", "http://a#"])
    ws.append([None, "http://orphan#"])
    ws.append([None, None])
    ws.append(["  ", None])
    assert last_data_row(ws) == 3
    assert keyless_rows(ws, {"prefix": 1, "namespace": 2}, "prefix") == [3]
