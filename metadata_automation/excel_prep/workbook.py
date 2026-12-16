"""Workbook helpers shared by the preparer and the prefix check."""

import re
from copy import copy
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.cell.rich_text import CellRichText
from openpyxl.utils import get_column_letter
from openpyxl.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from metadata_automation.excel_prep.report import Report

NON_CLASS_SHEETS = ("Info", "User Guide", "prefixes", "classes")
IRI_SUFFIX = "(IRI)"

_CURIE = re.compile(r"^([A-Za-z_][\w.-]*):(?!//)(\S*)$")


def load_source(path: Path, report: Report | None = None) -> Workbook:
    """Load a metadata Excel as every command reads it: with rich text, and without values that are only links.

    With ``report``, cells that only held a link and namespaces on 'prefixes' whose link points elsewhere are listed as
    issues.
    """
    wb = load_workbook(path, rich_text=True)
    _clear_link_only_values(wb, path, report)
    if report is not None and "prefixes" in wb.sheetnames:
        _check_namespace_links(wb["prefixes"], report)
    return wb


def _clear_link_only_values(wb: Workbook, path: Path, report: Report | None = None) -> None:
    """Empty the cells of ``wb`` whose only content is a hyperlink; ``path`` is the file ``wb`` was loaded from.

    openpyxl gives an empty cell that has a hyperlink the link target as its value. In Excel that cell is empty, so the
    value is removed again and, with ``report``, listed as an issue; otherwise a stale link would count as a filled
    cell, and saving would turn it into text.
    """
    linked = _linked_cells(wb)
    if not linked:
        return
    stored = _stored_cells(path, list(linked))
    for title, cells in linked.items():
        ws = wb[title]
        for cell in cells:
            if (cell.row, cell.column) in stored[title]:
                continue
            cell.value = None
            if report is not None:
                report.issue(title, cell.row, _header(ws, cell.column), "hyperlink without text; read as empty")


def _linked_cells(wb: Workbook) -> dict[str, list[Cell]]:
    """Per sheet, the cells that have a hyperlink; sheets without any are left out."""
    linked = {ws.title: [c for row in ws.iter_rows() for c in row if c.hyperlink is not None] for ws in wb.worksheets}
    return {title: cells for title, cells in linked.items() if cells}


def _stored_cells(path: Path, titles: list[str]) -> dict[str, set[tuple[int, int]]]:
    """Coordinates of the cells that hold a value in the file; read-only mode does not read hyperlinks."""
    wb = load_workbook(path, read_only=True)
    try:
        return {
            title: {
                (c.row, c.column) for row in wb[title].iter_rows() for c in row if getattr(c, "value", None) is not None
            }
            for title in titles
        }
    finally:
        wb.close()


def _header(ws: Worksheet, col: int) -> str:
    value = ws.cell(row=1, column=col).value
    return get_column_letter(col) if is_empty(value) else str(value).strip()


def _check_namespace_links(ws: Worksheet, report: Report) -> None:
    """A namespace whose hyperlink points elsewhere was probably edited as text only. Excel drops an empty '#'."""
    col = headers(ws).get("namespace")
    if col is None:
        return
    for row in range(2, ws.max_row + 1):
        cell = ws.cell(row=row, column=col)
        namespace = text(ws, row, col)
        if cell.hyperlink is None or not namespace:
            continue
        link = (cell.hyperlink.target or "") + (f"#{cell.hyperlink.location}" if cell.hyperlink.location else "")
        if link.rstrip("#") != namespace.rstrip("#"):
            report.issue(ws.title, row, "namespace", f"hyperlink points to '{link}', not to the namespace")


def last_data_row(ws: Worksheet) -> int:
    """The lowest row with a non-empty cell in any column; 1 (the header) for a sheet without data."""
    return max((c.row for row in ws.iter_rows(min_row=2) for c in row if not is_empty(c.value)), default=1)


def keyless_rows(ws: Worksheet, cols: dict[str, int], key: str) -> list[int]:
    """Rows below the header with data but an empty ``key`` cell."""
    return [
        r
        for r in range(2, ws.max_row + 1)
        if not text(ws, r, cols.get(key)) and any(not is_empty(c.value) for c in ws[r])
    ]


def class_sheet_names(wb: Workbook) -> list[str]:
    """Every sheet except the general ones is a class sheet."""
    return [name for name in wb.sheetnames if name not in NON_CLASS_SHEETS]


def headers(ws: Worksheet) -> dict[str, int]:
    """Map stripped header names to 1-based column indices."""
    return {str(c.value).strip(): c.column for c in ws[1] if not is_empty(c.value)}


def ensure_columns(ws: Worksheet, columns: list[str], report: Report) -> tuple[dict[str, int], list[str]]:
    """Append missing columns after the last column with data. Returns the headers and the added names.

    Data in columns without a header is reported, as the modeler may have meant it as a pipeline column.
    """
    cols = headers(ws)
    for col in _unheaded_data_columns(ws, cols):
        report.issue(ws.title, None, f"column {get_column_letter(col)}", "data in column without header")
    added = []
    last = _last_data_column(ws)
    for name in columns:
        if name not in cols:
            last += 1
            ws.cell(row=1, column=last, value=name)
            cols[name] = last
            added.append(name)
    return cols, added


def _last_data_column(ws: Worksheet) -> int:
    """Index of the right-most column with a non-empty cell, 0 for an empty sheet."""
    return max((c.column for row in ws.iter_rows() for c in row if not is_empty(c.value)), default=0)


def _unheaded_data_columns(ws: Worksheet, cols: dict[str, int]) -> list[int]:
    """Columns without a header that have a non-empty cell below the header."""
    headed = set(cols.values())
    cells = (c for row in ws.iter_rows(min_row=2) for c in row)
    return sorted({c.column for c in cells if c.column not in headed and not is_empty(c.value)})


def copy_column_format(ws: Worksheet, src_col: int, dst_col: int) -> None:
    """Copy cell styles and width of ``src_col`` onto ``dst_col``, header row included."""
    for row in range(1, ws.max_row + 1):
        src = ws.cell(row=row, column=src_col)
        if src.has_style:
            ws.cell(row=row, column=dst_col)._style = copy(src._style)
    src_dim = ws.column_dimensions[get_column_letter(src_col)]
    if src_dim.width:
        ws.column_dimensions[get_column_letter(dst_col)].width = src_dim.width


def is_empty(value) -> bool:
    return value is None or (isinstance(value, (str, CellRichText)) and not str(value).strip())


def text(ws: Worksheet, row: int, col: int | None) -> str:
    """Cell value as a stripped string, empty when missing."""
    if col is None:
        return ""
    value = ws.cell(row=row, column=col).value
    return "" if is_empty(value) else str(value).strip()


def data_rows(ws: Worksheet, cols: dict[str, int], keys: tuple[str, ...]) -> list[int]:
    """Row numbers below the header where any of the ``keys`` columns has a value."""
    key_cols = [cols[k] for k in keys if k in cols]
    return [r for r in range(2, ws.max_row + 1) if any(text(ws, r, c) for c in key_cols)]


def property_rows(ws: Worksheet, cols: dict[str, int]) -> list[int]:
    return data_rows(ws, cols, ("Property label", "Property URI"))


def split_iri_suffix(value: str) -> tuple[str, bool]:
    """Split ``"dct:Standard (IRI)"`` into ``("dct:Standard", True)``."""
    value = value.strip()
    if value.endswith(IRI_SUFFIX):
        return value[: -len(IRI_SUFFIX)].strip(), True
    return value, False


def curie_prefix(value: str) -> str | None:
    """Prefix of a CURIE, or None for full IRIs and values without a prefix."""
    match = _CURIE.match(value.strip())
    return match.group(1) if match else None


def is_literal(value: str) -> bool:
    """Only rdfs:Literal and the xsd datatypes are literal ranges."""
    value = value.strip()
    return value == "rdfs:Literal" or curie_prefix(value) == "xsd"


def parse_bool(value) -> bool | None:
    """Excel booleans and their text forms; None when empty or unrecognised."""
    if isinstance(value, bool):
        return value
    if is_empty(value):
        return None
    lowered = str(value).strip().lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    return None


def property_uri(wb: Workbook, sheet: str, row: int | None) -> str | None:
    """Property URI of a class sheet row, or None for other sheets and sheet-level locations."""
    if not row or sheet not in class_sheet_names(wb):
        return None
    ws = wb[sheet]
    return text(ws, row, headers(ws).get("Property URI")) or None


def set_value(ws: Worksheet, row: int, col: int, value: str, report: Report, column: str, reason: str) -> None:
    """Write ``value`` and report the change with its ``reason``."""
    old = text(ws, row, col)
    ws.cell(row=row, column=col, value=value)
    change = f"'{old}' -> '{value}'" if old else f"set to '{value}'"
    report.change(ws.title, row, column, f"{change} ({reason})")
