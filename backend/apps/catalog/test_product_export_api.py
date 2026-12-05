"""API tests for the product Excel export endpoint (T-504).

Covers GET /api/v1/products/export/?format=xlsx:
- IsAuthenticated required (401 without token)
- Default (?format= omitted) and ?format=xlsx both return .xlsx
- Invalid ?format (e.g. csv) returns 400 VALIDATION_ERROR
- Non-GET methods return 405 METHOD_NOT_ALLOWED
- Export writes all products with current master data; stock columns
  (opening_qty, buying_price) use StockService quantities
- List filters (company, is_active, search, stock_status, billing_ready)
  work identically on export; invalid filter returns 400
- Round-trip re-import: exported bytes parse cleanly, validate cleanly, and
  commit leaves existing stock untouched
"""

import os
import tempfile
from datetime import date
from decimal import Decimal

import pytest
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import (
    approve_gst_rate,
    give_opening_stock,
    make_company,
    make_product,
)

from apps.catalog.models import Product
from apps.core.import_pipeline import TEMPLATE_HEADERS, parse_import_file
from apps.core.models import ImportJob

pytestmark = pytest.mark.api

EXPORT_URL = "/api/v1/products/export/"
VALIDATE_URL = "/api/v1/import/products/validate/"
COMMIT_URL = "/api/v1/import/products/commit/"

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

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


def _owner_client():
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = User.objects.create_user(username="t504_exp_owner", password="SecurePass123!")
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


def _read_products_sheet(response):
    path = _save_response_to_temp(response)
    try:
        wb = load_workbook(path)
        ws = wb["Products"]
        return [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _dec(value):
    if value is None:
        return None
    return Decimal(str(value))


def _commit(client, job_id, rows, key=None):
    headers = {}
    if key is not None:
        headers["HTTP_IDEMPOTENCY-KEY"] = key
    return client.post(
        COMMIT_URL,
        {"job_id": job_id, "clear_blank_fields": False, "rows": rows},
        format="json",
        **headers,
    )


class TestProductExportAPI(TestCase):
    """Tests for GET /api/v1/products/export/ (T-504)."""

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()
        self.company = make_company(name="Berger")
        self.other_company = make_company(name="Asian Paints")

        self.tracked = make_product(
            company=self.company,
            product_code="BGR-WM-P1-20L",
            product_type="Walmasta",
            sub_type="P1",
            pack_size=Decimal("20"),
            pack_unit="LTR",
            category="Interiors",
            sub_sub_type=None,
            selling_price=Decimal("3400.00"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
            min_stock=Decimal("2"),
            track_stock=True,
            is_active=True,
            description="Test paint",
        )
        give_opening_stock(
            self.tracked,
            Decimal("4"),
            Decimal("3000.00"),
            date.today(),
        )

        self.untracked = make_product(
            company=self.company,
            product_code="BGR-BL-4IN-1PC",
            product_type="Blade",
            pack_size=Decimal("1"),
            pack_unit="PCS",
            selling_price=None,
            gst_rate=None,
            hsn_code=None,
            min_stock=None,
            track_stock=False,
            is_active=False,
            description=None,
        )

        self.other = make_product(
            company=self.other_company,
            product_code="ASP-EXT-1L",
            product_type="Exterior",
            pack_size=Decimal("1"),
            pack_unit="LTR",
            selling_price=Decimal("500.00"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
            min_stock=None,
            track_stock=True,
            is_active=True,
            description=None,
        )

    def test_export_requires_auth(self):
        client = APIClient()
        response = client.get(EXPORT_URL)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_export_default_and_format_xlsx(self):
        for url in (EXPORT_URL, EXPORT_URL + "?format=xlsx"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, status.HTTP_200_OK, url)
            self.assertEqual(response["Content-Type"], XLSX_CONTENT_TYPE)
            self.assertIn("attachment", response["Content-Disposition"])
            self.assertIn(".xlsx", response["Content-Disposition"])
            rows = _read_products_sheet(response)
            self.assertEqual(rows[0], TEMPLATE_HEADERS)
            self.assertEqual(len(rows) - 1, 3)

    def test_export_invalid_format_returns_400(self):
        response = self.client.get(EXPORT_URL + "?format=csv")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_export_unknown_format_returns_400(self):
        response = self.client.get(EXPORT_URL + "?format=ods")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_export_post_put_patch_delete_return_405(self):
        for method in ("post", "put", "patch", "delete"):
            response = getattr(self.client, method)(EXPORT_URL)
            self.assertEqual(
                response.status_code,
                status.HTTP_405_METHOD_NOT_ALLOWED,
                f"{method.upper()} should return 405",
            )
            self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    def test_export_writes_all_products_with_current_data(self):
        response = self.client.get(EXPORT_URL + "?format=xlsx")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        self.assertEqual(rows[0], TEMPLATE_HEADERS)
        data_rows = rows[1:]
        self.assertEqual(len(data_rows), 3)
        by_code = {r[COL_PRODUCT_CODE]: r for r in data_rows}

        tracked = by_code["BGR-WM-P1-20L"]
        self.assertEqual(tracked[COL_COMPANY], "Berger")
        self.assertEqual(tracked[COL_CATEGORY], "Interiors")
        self.assertEqual(tracked[COL_PRODUCT_TYPE], "Walmasta")
        self.assertEqual(tracked[COL_SUB_TYPE], "P1")
        self.assertIsNone(tracked[COL_SUB_SUB_TYPE])
        self.assertEqual(_dec(tracked[COL_PACK_SIZE]), Decimal("20"))
        self.assertEqual(tracked[COL_PACK_UNIT], "LTR")
        self.assertEqual(_dec(tracked[COL_OPENING_QTY]), Decimal("4"))
        self.assertEqual(_dec(tracked[COL_BUYING_PRICE]), Decimal("3000.00"))
        self.assertEqual(_dec(tracked[COL_SELLING_PRICE]), Decimal("3400.00"))
        self.assertEqual(_dec(tracked[COL_GST_RATE]), Decimal("18.00"))
        self.assertEqual(tracked[COL_HSN_CODE], "3208")
        self.assertEqual(_dec(tracked[COL_MIN_STOCK]), Decimal("2"))
        self.assertEqual(tracked[COL_TRACK_STOCK], "Y")
        self.assertEqual(tracked[COL_ACTIVE], "Y")
        self.assertEqual(tracked[COL_DESCRIPTION], "Test paint")

        untracked = by_code["BGR-BL-4IN-1PC"]
        self.assertEqual(_dec(untracked[COL_OPENING_QTY]), Decimal("0"))
        self.assertIsNone(_dec(untracked[COL_BUYING_PRICE]))
        self.assertIsNone(_dec(untracked[COL_SELLING_PRICE]))
        self.assertIsNone(_dec(untracked[COL_GST_RATE]))
        self.assertIsNone(untracked[COL_HSN_CODE])
        self.assertIsNone(_dec(untracked[COL_MIN_STOCK]))
        self.assertEqual(untracked[COL_TRACK_STOCK], "N")
        self.assertEqual(untracked[COL_ACTIVE], "N")
        self.assertIsNone(untracked[COL_DESCRIPTION])

    def test_export_stock_fields_use_stock_service_quantities(self):
        response = self.client.get(EXPORT_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        by_code = {r[COL_PRODUCT_CODE]: r for r in rows[1:]}
        tracked = by_code["BGR-WM-P1-20L"]
        product = Product.objects.get(product_code="BGR-WM-P1-20L")
        self.assertEqual(_dec(tracked[COL_OPENING_QTY]), product.qty_on_hand)
        self.assertEqual(_dec(tracked[COL_BUYING_PRICE]), product.avg_buying_price)

    def test_export_honours_company_filter(self):
        response = self.client.get(f"{EXPORT_URL}?company={self.other_company.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        self.assertEqual(len(rows) - 1, 1)
        self.assertEqual(rows[1][COL_PRODUCT_CODE], "ASP-EXT-1L")

    def test_export_honours_is_active_filter(self):
        response = self.client.get(f"{EXPORT_URL}?is_active=true")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        codes = {r[COL_PRODUCT_CODE] for r in rows[1:]}
        self.assertEqual(codes, {"BGR-WM-P1-20L", "ASP-EXT-1L"})

    def test_export_honours_search_filter(self):
        response = self.client.get(f"{EXPORT_URL}?search=Walmasta")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        self.assertEqual(len(rows) - 1, 1)
        self.assertEqual(rows[1][COL_PRODUCT_CODE], "BGR-WM-P1-20L")

    def test_export_honours_stock_status_in(self):
        response = self.client.get(f"{EXPORT_URL}?stock_status=in")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        codes = {r[COL_PRODUCT_CODE] for r in rows[1:]}
        self.assertEqual(codes, {"BGR-WM-P1-20L"})

    def test_export_honours_billing_ready_true(self):
        response = self.client.get(f"{EXPORT_URL}?billing_ready=true")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        codes = {r[COL_PRODUCT_CODE] for r in rows[1:]}
        self.assertEqual(codes, {"BGR-WM-P1-20L", "ASP-EXT-1L"})

    def test_export_invalid_filter_returns_400(self):
        response = self.client.get(f"{EXPORT_URL}?stock_status=bad")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_export_invalid_boolean_filter_returns_400(self):
        response = self.client.get(f"{EXPORT_URL}?is_active=yes")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")


class TestProductExportEmptyDB(TestCase):
    """Export with no products returns a header-only workbook.

    Products cannot be deleted (deactivate only), so this test case never
    creates any product; the test database starts empty of products (migrations
    seed only AppSettings and the 0.00 GST rate).
    """

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()

    def test_export_empty_db_is_header_only(self):
        response = self.client.get(EXPORT_URL + "?format=xlsx")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = _read_products_sheet(response)
        self.assertEqual(rows, [TEMPLATE_HEADERS])


class TestProductExportRoundTrip(TestCase):
    """Round-trip: export -> parse -> validate -> commit, stock untouched."""

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()
        self.company = make_company(name="Berger")

        self.stocked = make_product(
            company=self.company,
            product_code="RT-STOCKED-1",
            product_type="Walmasta",
            sub_type="P1",
            pack_size=Decimal("20"),
            pack_unit="LTR",
            selling_price=Decimal("3400.00"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
            min_stock=Decimal("2"),
            track_stock=True,
            is_active=True,
            description="Stocked paint",
        )
        give_opening_stock(
            self.stocked,
            Decimal("4"),
            Decimal("3000.00"),
            date.today(),
        )

        self.unstocked = make_product(
            company=self.company,
            product_code="RT-UNSTOCKED-1",
            product_type="Blade",
            pack_size=Decimal("1"),
            pack_unit="PCS",
            selling_price=None,
            gst_rate=None,
            hsn_code=None,
            min_stock=None,
            track_stock=False,
            is_active=True,
            description="Unstocked blade",
        )

    def test_round_trip_export_parse_validate_commit_stock_untouched(self):
        # 1. Export.
        response = self.client.get(EXPORT_URL + "?format=xlsx")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        path = _save_response_to_temp(response)
        try:
            # 2. Parse with parse_import_file.
            parsed = parse_import_file(path, "products")
            self.assertTrue(parsed["header_ok"], parsed["header_errors"])
            self.assertEqual(parsed["row_count"], 2)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

        # 3. Upload to validate.
        path = _save_response_to_temp(self.client.get(EXPORT_URL + "?format=xlsx"))
        try:
            with open(path, "rb") as fh:
                validate_response = self.client.post(
                    VALIDATE_URL,
                    {"file": fh},
                    format="multipart",
                )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(validate_response.status_code, status.HTTP_200_OK)
        data = validate_response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["error_rows"], 0)
        self.assertEqual(data["total_rows"], 2)

        # 4. Commit.
        stocked_before = Product.objects.get(product_code="RT-STOCKED-1").qty_on_hand
        import uuid

        commit_response = _commit(
            self.client,
            data["job_id"],
            data["rows"],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(commit_response.status_code, status.HTTP_200_OK, commit_response.content)
        commit_data = commit_response.json()
        self.assertEqual(commit_data["status"], ImportJob.STATUS_COMMITTED)
        self.assertEqual(commit_data["updated_products"], 2)
        self.assertEqual(commit_data["created_products"], 0)
        self.assertEqual(commit_data["created_stock_movements"], 0)

        # 5. Existing stock untouched.
        stocked_after = Product.objects.get(product_code="RT-STOCKED-1").qty_on_hand
        self.assertEqual(stocked_after, stocked_before)
