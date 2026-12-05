"""API tests for the product import template download endpoint (T-504).

Covers GET /api/v1/import/products/template/:
- IsAuthenticated required (401 without token)
- Serves the real template file from docs/templates/product-import-template.xlsx
- .xlsx file response with the standard spreadsheet content type and a
  Content-Disposition attachment
- Downloaded template contains all 4 sheets (Instructions, Products, Example,
  Lists) and the Products sheet header row matches TEMPLATE_HEADERS exactly
- Template parses cleanly through parse_import_file
- Non-GET methods return 405 METHOD_NOT_ALLOWED
"""

import os
import tempfile

import pytest
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import approve_gst_rate

from apps.catalog.models import Company, Product
from apps.core.import_pipeline import TEMPLATE_HEADERS, parse_import_file
from apps.core.models import ImportJob
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

TEMPLATE_SHEETS = ["Instructions", "Products", "Example", "Lists"]

COL_PRODUCT_CODE = 0
COL_COMPANY = 1
COL_CATEGORY = 2
COL_PRODUCT_TYPE = 3
COL_SUB_TYPE = 4
COL_SUB_SUB_TYPE = 5
COL_PACK_SIZE = 6
COL_PACK_UNIT = 7
COL_OPENING_QTY = 8
COL_BUYING_PRICE = 9
COL_SELLING_PRICE = 10
COL_GST_RATE = 11
COL_HSN_CODE = 12
COL_MIN_STOCK = 13
COL_TRACK_STOCK = 14
COL_ACTIVE = 15
COL_DESCRIPTION = 16

VALID_ROW = [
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
    "18.00",
    "3208",
    2,
    "Y",
    "Y",
    None,
]


def _owner_client():
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = User.objects.create_user(username="t504_tpl_owner", password="SecurePass123!")
    client = APIClient()
    client.force_authenticate(user)
    return client


def _save_response_to_temp(response):
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    try:
        with os.fdopen(fd, "wb") as fh:
            for chunk in response.streaming_content:
                fh.write(chunk)
        return path
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _read_workbook(response):
    path = _save_response_to_temp(response)
    try:
        return load_workbook(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


class TestProductTemplateAPI(TestCase):
    """Tests for GET /api/v1/import/products/template/ (T-504)."""

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()
        self.before = {
            "company": Company.objects.count(),
            "product": Product.objects.count(),
            "stock_movement": StockMovement.objects.count(),
            "import_job": ImportJob.objects.count(),
        }

    def test_template_requires_auth(self):
        client = APIClient()
        response = client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_template_returns_200_with_auth(self):
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], XLSX_CONTENT_TYPE)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("product-import-template.xlsx", response["Content-Disposition"])

    def test_template_contains_all_four_sheets(self):
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        wb = _read_workbook(response)
        self.assertEqual(wb.sheetnames, TEMPLATE_SHEETS)

    def test_template_products_sheet_matches_TEMPLATE_HEADERS(self):
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        wb = _read_workbook(response)
        ws = wb["Products"]
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        self.assertEqual(rows[0], TEMPLATE_HEADERS)

    def test_template_products_sheet_no_data_rows(self):
        """The template's Products sheet has a header row only (no data rows).

        The real template file may carry empty formatted rows beyond the header;
        those are blank and are skipped by parse_import_file.
        """
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        wb = _read_workbook(response)
        ws = wb["Products"]
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        self.assertEqual(rows[0], TEMPLATE_HEADERS)
        for row in rows[1:]:
            self.assertTrue(all(cell is None or cell == "" for cell in row), row)

    def test_template_parses_cleanly_with_parse_import_file(self):
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        path = _save_response_to_temp(response)
        try:
            parsed = parse_import_file(path, "products")
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertTrue(parsed["header_ok"], parsed["header_errors"])
        self.assertEqual(parsed["row_count"], 0)
        self.assertEqual(parsed["rows"], [])

    def test_template_nothing_saved(self):
        response = self.client.get("/api/v1/import/products/template/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        after = {
            "company": Company.objects.count(),
            "product": Product.objects.count(),
            "stock_movement": StockMovement.objects.count(),
            "import_job": ImportJob.objects.count(),
        }
        for key in after:
            self.assertEqual(after[key], self.before[key])

    def test_template_post_put_patch_delete_return_405(self):
        for method in ("post", "put", "patch", "delete"):
            response = getattr(self.client, method)("/api/v1/import/products/template/")
            self.assertEqual(
                response.status_code,
                status.HTTP_405_METHOD_NOT_ALLOWED,
                f"{method.upper()} should return 405",
            )
            self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")


class TestTemplateValidRowStillImports(TestCase):
    """Sanity check: a row matching the template header still validates (T-501/T-502 guard)."""

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()

    def test_valid_row_validates(self):
        from openpyxl import Workbook

        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = "Products"
            ws.append(TEMPLATE_HEADERS)
            ws.append(VALID_ROW)
            wb.save(path)
            wb.close()
            with open(path, "rb") as fh:
                response = self.client.post(
                    "/api/v1/import/products/validate/",
                    {"file": fh},
                    format="multipart",
                )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(response.json()["error_rows"], 0)
