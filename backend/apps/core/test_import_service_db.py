"""DB tests for the ImportJob model and import pipeline (T-501)."""

import os
import tempfile
from io import BytesIO

import pytest
from django.test import TestCase
from openpyxl import Workbook, load_workbook

from apps.core.import_pipeline import (
    ImportPipelineError,
    build_error_report,
    build_error_report_xlsx,
    create_import_job,
    parse_import_file,
    validate_import_rows,
)
from apps.core.models import ImportJob

pytestmark = pytest.mark.db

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


def _write_workbook(path, rows):
    """Write a workbook to `path` with a 'Products' sheet."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(TEMPLATE_HEADERS)
    for row in rows:
        ws.append(row)
    wb.save(path)
    wb.close()


class TestImportJobModel(TestCase):
    """Tests for the ImportJob model."""

    def test_create_import_job(self):
        job = ImportJob.objects.create(
            entity="products",
            filename="stock.xlsx",
            status="VALIDATED",
            total_rows=10,
            valid_rows=8,
            error_rows=2,
            errors_json=[{"row": 2, "errors": {}}],
        )
        self.assertEqual(job.entity, "products")
        self.assertEqual(job.status, "VALIDATED")
        self.assertEqual(job.total_rows, 10)
        self.assertEqual(job.valid_rows, 8)
        self.assertEqual(job.error_rows, 2)
        self.assertIsNone(job.committed_at)
        self.assertIsNotNone(job.created_at)

    def test_str_representation(self):
        job = ImportJob.objects.create(entity="products", filename="stock.xlsx", status="COMMITTED")
        self.assertIn("products", str(job))
        self.assertIn("stock.xlsx", str(job))
        self.assertIn("COMMITTED", str(job))

    def test_default_status_is_failed(self):
        job = ImportJob.objects.create(entity="products", filename="x.xlsx")
        self.assertEqual(job.status, "FAILED")


class TestImportServiceDB(TestCase):
    """Tests for import pipeline service functions that touch the DB."""

    def test_create_import_job_service(self):
        job = create_import_job(
            entity="products",
            filename="stock.xlsx",
            total_rows=5,
            valid_rows=5,
            error_rows=0,
            status=ImportJob.STATUS_VALIDATED,
        )
        self.assertEqual(ImportJob.objects.count(), 1)
        self.assertEqual(job.filename, "stock.xlsx")
        self.assertEqual(job.valid_rows, 5)

    def test_parse_then_validate_end_to_end(self):
        """Parse a valid file then validate its rows."""
        rows = [
            [
                "BGR-WM-P1-20L",
                "Berger",
                "Interiors",
                "Walmasta",
                "P1",
                None,
                20,
                "LTR",
                4,
                "3000",
                "3400",
                None,
                None,
                2,
                "Y",
                "Y",
                None,
            ],
            [
                "BGR-BIS-PO-10L",
                "Berger",
                "Interiors",
                "Bison",
                "PO",
                None,
                10,
                "LTR",
                5,
                "1300",
                None,
                None,
                None,
                None,
                "Y",
                "Y",
                None,
            ],
        ]
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            _write_workbook(path, rows)
            parsed = parse_import_file(path, "products")
        finally:
            try:
                os.unlink(path)
            except PermissionError:  # Windows file lock; file already read
                pass
        self.assertTrue(parsed["header_ok"])
        self.assertEqual(parsed["row_count"], 2)

        valid, errors = validate_import_rows(parsed["rows"], "products")
        self.assertEqual(len(valid), 2)
        self.assertEqual(len(errors), 0)

    def test_parse_then_validate_with_errors(self):
        """Parse a file then catch validation errors."""
        rows = [
            [
                "",
                "Berger",
                "Interiors",
                "Walmasta",
                "P1",
                None,
                20,
                "LTR",
                4,
                "3000",
                None,
                None,
                None,
                None,
                "Y",
                "Y",
                None,
            ],
            [
                "BGR-WM-P1-20L",
                "Berger",
                "Interiors",
                "Walmasta",
                "P1",
                None,
                0,
                "LTR",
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
        ]
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            _write_workbook(path, rows)
            parsed = parse_import_file(path, "products")
        finally:
            try:
                os.unlink(path)
            except PermissionError:  # Windows file lock; file already read
                pass
        self.assertTrue(parsed["header_ok"])

        valid, errors = validate_import_rows(parsed["rows"], "products")
        self.assertEqual(len(valid), 0)
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0]["row"], 2)
        self.assertIn("product_code", errors[0]["errors"])
        self.assertEqual(errors[1]["row"], 3)
        self.assertIn("pack_size", errors[1]["errors"])

    def test_build_error_report(self):
        errors = [
            {"row": 2, "errors": {"product_code": ["Required"]}},
        ]
        report = build_error_report("products", "test.xlsx", errors, total_rows=1, valid_rows=0)
        self.assertEqual(report["entity"], "products")
        self.assertEqual(report["filename"], "test.xlsx")
        self.assertEqual(report["total_rows"], 1)
        self.assertEqual(report["valid_rows"], 0)
        self.assertEqual(report["error_rows"], 1)
        self.assertEqual(len(report["rows"]), 1)

    def test_build_error_report_xlsx_output(self):
        """Downloadable error report helper returns xlsx bytes."""
        report = build_error_report(
            "products",
            "test.xlsx",
            [{"row": 2, "errors": {"product_code": ["Required"]}}],
            total_rows=1,
            valid_rows=0,
        )
        data = build_error_report_xlsx(report)
        self.assertIsInstance(data, bytes)
        self.assertGreater(len(data), 0)

        wb = load_workbook(BytesIO(data))
        ws = wb.active
        self.assertEqual(ws.title, "Import Errors")
        self.assertEqual(ws.cell(row=2, column=1).value, 2)
        self.assertEqual(ws.cell(row=2, column=2).value, "product_code")
        self.assertEqual(ws.cell(row=2, column=3).value, "Required")

    def test_reject_file_over_max_rows(self):
        """Files over MAX_ROWS are rejected."""
        wb = Workbook()
        ws = wb.active
        ws.title = "Products"
        ws.append(TEMPLATE_HEADERS)
        for i in range(5001):
            ws.append(
                [
                    f"CODE-{i}",
                    "Berger",
                    "Interiors",
                    "Walmasta",
                    "P1",
                    None,
                    1,
                    "LTR",
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    "Y",
                    "Y",
                    None,
                ]
            )
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            wb.save(path)
            wb.close()
            parsed = parse_import_file(path, "products")
        finally:
            try:
                os.unlink(path)
            except PermissionError:  # Windows file lock; file already read
                pass
        self.assertFalse(parsed["header_ok"])
        self.assertTrue(any("5000" in e for e in parsed["header_errors"]))

    def test_import_pipeline_error_raised(self):
        with self.assertRaises(ImportPipelineError):
            raise ImportPipelineError("boom")
