"""Workbook parsing limits and normal accounting exports."""

import io
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from app.documents import extractor


def workbook_bytes():
    wb = Workbook()
    ws = wb.active
    ws.title = "Purchase Register"
    ws.append(["Invoice Number", "Supplier", "Taxable Value"])
    ws.append(["0001", "Synthetic supplier A", 1000.01])
    ws.append(["0002", "Synthetic supplier B", 99.99])
    buffer = io.BytesIO()
    wb.save(buffer)
    wb.close()
    return buffer.getvalue()


def test_correct_workbook_values_and_evidence():
    content = workbook_bytes()
    result = extractor.extract_document_data("books.xlsx", content)
    assert result["parse_error"] is None
    assert result["row_count"] == 2
    assert [r["original_invoice_id"] for r in result["rows"]] == ["0001", "0002"]
    assert [r["taxable_value_paise"] for r in result["rows"]] == [100001, 9999]
    assert [r["source_row_number"] for r in result["rows"]] == [2, 3]
    assert [r["worksheet_name"] for r in result["rows"]] == ["Purchase Register"] * 2


@pytest.mark.parametrize("limit, value", [
    ("XLSX_EXPANDED_LIMIT", 1),
    ("XLSX_MEMBER_LIMIT", 1),
    ("XLSX_ROW_LIMIT", 2),
    ("XLSX_COLUMN_LIMIT", 2),
    ("XLSX_CELL_LIMIT", 8),
])
def test_oversized_workbook_returns_no_partial_rows(monkeypatch, limit, value):
    monkeypatch.setattr(extractor, limit, value)
    result = extractor.extract_document_data("books.xlsx", workbook_bytes())
    assert result["parse_error"] and "limit" in result["parse_error"]
    assert result["rows"] == []


def test_inaccurate_dimensions_do_not_hide_invoices():
    source, target = io.BytesIO(workbook_bytes()), io.BytesIO()
    with ZipFile(source) as original, ZipFile(target, "w") as modified:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                assert b'ref="A1:C3"' in data
                data = data.replace(b'ref="A1:C3"', b'ref="A1:A1"')
            modified.writestr(item, data)
    result = extractor.extract_document_data("books.xlsx", target.getvalue())
    assert result["parse_error"] is None
    assert result["row_count"] == 2
