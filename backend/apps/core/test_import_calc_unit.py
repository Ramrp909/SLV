"""Unit tests for the import parser/validator (T-501).

Pure logic, no database. Fixtures are built programmatically from the
template header layout in docs/templates/product-import-template.xlsx.
Tests also load the real template and real saved .xlsx files on disk
(without mocking load_workbook) to exercise Windows file-locking and
formula detection.
"""

from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from django.conf import settings
from openpyxl import Workbook, load_workbook

from apps.core.import_pipeline import (
    ImportPipelineError,
    build_error_report,
    build_error_report_xlsx,
    parse_import_file,
    validate_import_rows,
)

pytestmark = pytest.mark.unit

TEMPLATE_HEADERS = [
    "product_code",
    "company",
    "category",
    "product_type",
    "sub_type",
    "sub_sub_type",
    "pack_size",
    "pack_unit",
    "opening_qty",
    "buying_price",
    "selling_price",
    "gst_rate",
    "hsn_code",
    "min_stock",
    "track_stock",
    "active",
    "description",
]

PACK_UNITS = {"LTR", "ML", "KG", "G", "PCS", "SET", "MTR"}

TEMPLATE_PATH = settings.BASE_DIR.parent / "docs" / "templates" / "product-import-template.xlsx"


def _row(
    code="BGR-WM-P1-20L",
    company="Berger",
    ptype="Walmasta",
    pack_size=20,
    pack_unit="LTR",
    excel_row=None,
    **overrides,
):
    base = dict(
        zip(
            TEMPLATE_HEADERS,
            [
                code,
                company,
                "Interiors",
                ptype,
                "P1",
                None,
                pack_size,
                pack_unit,
                None,
                None,
                None,
                None,
                None,
                None,
                "Y",
                "Y",
                None,
            ],
            strict=False,
        )
    )
    base.update(overrides)
    if excel_row is not None:
        base["_excel_row"] = excel_row
    return base


def _make_workbook_file(tmp_path, rows, filename="import.xlsx"):
    """Write a workbook to tmp_path and return the path."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(TEMPLATE_HEADERS)
    for row in rows:
        ws.append([row.get(h) for h in TEMPLATE_HEADERS])
    path = Path(tmp_path) / filename
    wb.save(path)
    wb.close()
    return str(path)


def test_parse_real_template_file():
    """Loading and parsing the real template file succeeds (no data rows)."""
    result = parse_import_file(str(TEMPLATE_PATH), "products")
    assert result["header_ok"] is True
    assert result["row_count"] == 0
    assert result["header_errors"] == []


def test_parse_real_template_wrong_entity():
    """Unsupported entity raises ImportPipelineError."""
    with pytest.raises(ImportPipelineError):
        parse_import_file(str(TEMPLATE_PATH), "customers")


def test_parse_real_xlsx_with_formula(tmp_path):
    """A real saved .xlsx file containing a formula is rejected without
    mocking load_workbook (formulas seen via data_only=False)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(TEMPLATE_HEADERS)
    ws.append(
        [
            "BGR-WM-P1-20L",
            "Berger",
            "Interiors",
            "Walmasta",
            "P1",
            None,
            20,
            "LTR",
            None,
            "=SUM(1,2)",
            None,
            None,
            None,
            None,
            "Y",
            "Y",
            None,
        ]
    )
    path = Path(tmp_path) / "formula.xlsx"
    wb.save(path)
    wb.close()

    result = parse_import_file(path, "products")
    assert result["header_ok"] is False
    assert any("formula" in e.lower() for e in result["header_errors"])


def test_parse_real_xlsx_file_not_found():
    """A missing file raises ImportPipelineError."""
    with pytest.raises(ImportPipelineError):
        parse_import_file("/nonexistent/path.xlsx", "products")


def test_validate_required_fields_missing():
    """Missing required fields produce row errors."""
    rows = [_row(code="", company="")]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert len(errors) == 1
    assert errors[0]["row"] == 2
    assert "product_code" in errors[0]["errors"]
    assert "company" in errors[0]["errors"]


def test_validate_pack_unit_not_in_list():
    """pack_unit must be in the allowed list."""
    rows = [_row(pack_unit="NOS")]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "pack_unit" in errors[0]["errors"]


def test_validate_buying_price_required_when_opening_qty():
    """buying_price required when opening_qty > 0."""
    rows = [_row(opening_qty=4)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "buying_price" in errors[0]["errors"]


def test_validate_positive_pack_size():
    """pack_size must be greater than 0."""
    rows = [_row(pack_size=0)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "pack_size" in errors[0]["errors"]


def test_validate_unique_code_case_insensitive():
    """product_code duplicates are case-insensitive (bgr-1 vs BGR-1)."""
    rows = [_row(code="bgr-1", excel_row=2), _row(code="BGR-1", excel_row=3)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 1
    assert valid[0]["product_code"] == "bgr-1"
    assert len(errors) == 1
    assert errors[0]["row"] == 3
    assert "product_code" in errors[0]["errors"]


def test_validate_valid_row_passes():
    """A fully valid row passes validation."""
    rows = [_row(code="BGR-WM-P1-20L", opening_qty=4, buying_price=Decimal("3000"))]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 1
    assert valid[0]["product_code"] == "BGR-WM-P1-20L"
    assert errors == []


def test_validate_optional_fields_blank_ok():
    """Optional fields may be blank."""
    rows = [_row(code="BGR-WM-P1-20L")]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 1
    assert errors == []


def test_validate_non_numeric_selling_price():
    """Non-numeric selling_price (e.g. 'abc', '₹500') produces row error."""
    for bad in ["abc", "₹500", True]:
        rows = [_row(selling_price=bad)]
        valid, errors = validate_import_rows(rows, "products")
        assert len(valid) == 0, bad
        assert errors[0]["row"] == 2, bad
        assert "selling_price" in errors[0]["errors"], bad


def test_validate_non_numeric_gst_rate():
    """Non-numeric gst_rate produces row error."""
    rows = [_row(gst_rate="abc")]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "gst_rate" in errors[0]["errors"]


def test_validate_non_numeric_min_stock():
    """Non-numeric min_stock (boolean) produces row error."""
    rows = [_row(min_stock=True)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "min_stock" in errors[0]["errors"]


def test_validate_nan_infinity_rejected():
    """NaN and Infinity are rejected as non-finite."""
    rows = [_row(buying_price=Decimal("NaN"))]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert "buying_price" in errors[0]["errors"]

    rows = [_row(buying_price=Decimal("Infinity"))]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert "buying_price" in errors[0]["errors"]

    rows = [_row(buying_price=Decimal("-Infinity"))]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert "buying_price" in errors[0]["errors"]


def test_validate_negative_opening_qty():
    """Negative opening_qty produces row error."""
    rows = [_row(opening_qty=-1)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "opening_qty" in errors[0]["errors"]


def test_validate_negative_min_stock():
    """Negative min_stock produces row error."""
    rows = [_row(min_stock=-5)]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 0
    assert errors[0]["row"] == 2
    assert "min_stock" in errors[0]["errors"]


def test_validate_selling_price_zero_or_negative():
    """selling_price <= 0 produces row error."""
    for bad in [0, -10]:
        rows = [_row(selling_price=bad)]
        valid, errors = validate_import_rows(rows, "products")
        assert len(valid) == 0, bad
        assert errors[0]["row"] == 2, bad
        assert "selling_price" in errors[0]["errors"], bad


def test_validate_gst_rate_out_of_range():
    """gst_rate outside 0..100 produces row error."""
    for bad in [-1, 101]:
        rows = [_row(gst_rate=bad)]
        valid, errors = validate_import_rows(rows, "products")
        assert len(valid) == 0, bad
        assert errors[0]["row"] == 2, bad
        assert "gst_rate" in errors[0]["errors"], bad


def test_blank_row_before_invalid_row_reports_true_row_number():
    """A blank row before an invalid row still reports the true Excel row
    number (row 4, not row 3)."""
    rows = [
        _row(code="VALID-1", excel_row=2),
        _row(code="", excel_row=4),  # row 3 was blank in Excel
    ]
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 1
    assert valid[0]["product_code"] == "VALID-1"
    assert len(errors) == 1
    assert errors[0]["row"] == 4, errors
    assert "product_code" in errors[0]["errors"]


def test_5000_rows_pass_in_validate():
    """Exactly 5,000 valid rows pass validate_import_rows directly."""
    rows = []
    for i in range(5000):
        rows.append(_row(code=f"CODE-{i:05d}", excel_row=i + 2))
    valid, errors = validate_import_rows(rows, "products")
    assert len(valid) == 5000
    assert len(errors) == 0


def test_5001_rows_pipeline_rejects(tmp_path):
    """5,001 data rows are rejected at parse level (row_errors path)."""
    path = _make_workbook_file(
        tmp_path,
        [_row(code=f"CODE-{i:05d}") for i in range(5001)],
        filename="big.xlsx",
    )
    result = parse_import_file(path, "products")
    assert result["header_ok"] is False
    assert any("5000" in e for e in result["header_errors"])


def test_5000_rows_plus_blank_pipeline_passes(tmp_path):
    """5,000 data rows plus trailing blank formatted row passes at parse level."""
    rows = [_row(code=f"CODE-{i:05d}") for i in range(5000)]
    path = _make_workbook_file(tmp_path, rows, filename="ok.xlsx")
    # Append a trailing blank formatted row by re-saving with an empty row.
    from openpyxl import load_workbook

    wb = load_workbook(path)
    ws = wb["Products"]
    ws.append([None] * len(TEMPLATE_HEADERS))
    wb.save(path)
    wb.close()

    result = parse_import_file(path, "products")
    assert result["header_ok"] is True
    assert result["row_count"] == 5000


def test_build_error_report_shape():
    """Error report has the expected shape."""
    errors = [
        {"row": 2, "errors": {"product_code": ["Required"]}},
        {"row": 3, "errors": {"pack_unit": ["Not in list"]}},
    ]
    report = build_error_report("products", "test.xlsx", errors, total_rows=2, valid_rows=0)
    assert report["entity"] == "products"
    assert report["filename"] == "test.xlsx"
    assert report["total_rows"] == 2
    assert report["valid_rows"] == 0
    assert report["error_rows"] == 2
    assert len(report["rows"]) == 2


def test_build_error_report_xlsx_output():
    """Downloadable error report helper returns xlsx bytes."""
    report = build_error_report(
        "products",
        "test.xlsx",
        [{"row": 2, "errors": {"product_code": ["Required"]}}],
        total_rows=1,
        valid_rows=0,
    )
    data = build_error_report_xlsx(report)
    assert isinstance(data, bytes)
    assert len(data) > 0
    # Verify it reopens as a valid workbook.
    wb = load_workbook(BytesIO(data))
    ws = wb.active
    assert ws.title == "Import Errors"
    assert ws.cell(row=2, column=1).value == 2
    assert ws.cell(row=2, column=2).value == "product_code"
    assert ws.cell(row=2, column=3).value == "Required"


def _make_workbook_with_headers(tmp_path, headers, data_rows, filename="hdr.xlsx"):
    """Build a workbook with custom headers/data on the Products sheet."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(headers)
    for row in data_rows:
        ws.append(row)
    path = Path(tmp_path) / filename
    wb.save(path)
    wb.close()
    return str(path)


def test_parse_wrong_headers_rejected(tmp_path):
    """Workbook with wrong/missing/reordered headers is rejected."""
    headers = ["product_code", "company", "wrong_col"]
    rows = [["X", "Berger", "Y"]]
    path = _make_workbook_with_headers(tmp_path, headers, rows)
    result = parse_import_file(path, "products")
    assert result["header_ok"] is False
    assert len(result["header_errors"]) > 0


def test_parse_missing_products_sheet(tmp_path):
    """Workbook without a Products sheet is rejected."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Other"
    ws.append(["a", "b"])
    path = Path(tmp_path) / "nosheet.xlsx"
    wb.save(path)
    wb.close()
    result = parse_import_file(path, "products")
    assert result["header_ok"] is False
    assert any("Products sheet" in e for e in result["header_errors"])


def test_parse_merged_cells_rejected(tmp_path):
    """Workbook with merged cells is rejected."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(TEMPLATE_HEADERS)
    ws.append(
        [
            "BGR-WM-P1-20L",
            "Berger",
            "Interiors",
            "Walmasta",
            "P1",
            None,
            20,
            "LTR",
            None,
            "3000",
            "3400",
            None,
            None,
            2,
            "Y",
            "Y",
            None,
        ]
    )
    ws.merge_cells("A2:B2")
    path = Path(tmp_path) / "merged.xlsx"
    wb.save(path)
    wb.close()
    result = parse_import_file(path, "products")
    assert result["header_ok"] is False
    assert any("merged" in e.lower() for e in result["header_errors"])
