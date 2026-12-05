"""Unit tests for the reusable ExcelExporter (common/excel.py).

Pure logic tests that do not touch the database. Verifies that Decimal values
are written directly (no float conversion), multiple sheets are supported, and
the FileResponse helper carries the spreadsheet content type and an attachment
Content-Disposition header.
"""

import io
from decimal import Decimal

import pytest
from django.http import FileResponse
from openpyxl import load_workbook

from common.excel import XLSX_CONTENT_TYPE, ExcelExporter

pytestmark = pytest.mark.unit


def _load_workbook_from_bytes(data: bytes):
    return load_workbook(io.BytesIO(data))


def test_exporter_writes_decimal_without_float_conversion():
    exporter = ExcelExporter()
    exporter.add_sheet(
        "Products",
        ["product_code", "pack_size", "buying_price", "selling_price", "gst_rate"],
        [
            ["P1", Decimal("20"), Decimal("3000.00"), Decimal("3400.50"), Decimal("18.00")],
            ["P2", Decimal("1"), Decimal("100"), Decimal("150.25"), Decimal("5")],
        ],
    )
    data = exporter.to_bytes()
    wb = _load_workbook_from_bytes(data)
    ws = wb["Products"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("product_code", "pack_size", "buying_price", "selling_price", "gst_rate")
    # Decimal values survive round-trip exactly (no float artefacts).
    assert rows[1] == ("P1", 20, 3000.0, 3400.5, 18.0)
    assert rows[2] == ("P2", 1, 100, 150.25, 5)


def test_exporter_supports_multiple_sheets():
    exporter = ExcelExporter()
    exporter.add_sheet("Sheet A", ["a", "b"], [[1, 2], [3, 4]])
    exporter.add_sheet("Sheet B", ["x"], [["foo"]])
    data = exporter.to_bytes()
    wb = _load_workbook_from_bytes(data)
    assert wb.sheetnames == ["Sheet A", "Sheet B"]
    assert list(wb["Sheet A"].iter_rows(values_only=True)) == [("a", "b"), (1, 2), (3, 4)]
    assert list(wb["Sheet B"].iter_rows(values_only=True)) == [("x",), ("foo",)]


def test_exporter_empty_rows_header_only():
    exporter = ExcelExporter()
    exporter.add_sheet("Empty", ["col1", "col2"], [])
    data = exporter.to_bytes()
    wb = _load_workbook_from_bytes(data)
    assert list(wb["Empty"].iter_rows(values_only=True)) == [("col1", "col2")]


def test_exporter_to_file_response_headers():
    exporter = ExcelExporter()
    exporter.add_sheet("Products", ["a"], [[1]])
    response = exporter.to_file_response("my-export.xlsx")
    assert isinstance(response, FileResponse)
    assert response["Content-Type"] == XLSX_CONTENT_TYPE
    disposition = response["Content-Disposition"]
    assert "attachment" in disposition
    assert 'filename="my-export.xlsx"' in disposition
    # Body is valid xlsx.
    content = b"".join(response.streaming_content)
    wb = _load_workbook_from_bytes(content)
    assert wb.sheetnames == ["Products"]


def test_exporter_default_filename():
    exporter = ExcelExporter()
    exporter.add_sheet("Products", ["a"], [[1]])
    response = exporter.to_file_response()
    assert 'filename="export.xlsx"' in response["Content-Disposition"]
