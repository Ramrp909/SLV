"""API tests for the product import validate/preview endpoint (T-502).

Tests exercise the HTTP layer for POST /api/v1/import/products/validate/
and the DB-aware validation (blueprint s15.8 checks 1-10). Pure parsing
logic remains covered by T-501 unit/db tests.

Every check has both a passing test and a failing/warning-triggered test.
A dedicated test proves nothing is written to Company/Product/StockMovement
(only an ImportJob row is recorded).
"""

import os
import tempfile
from decimal import Decimal

import pytest
from django.test import TestCase
from openpyxl import Workbook
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import approve_gst_rate, make_company

from apps.catalog.models import Company, Product
from apps.core.import_pipeline import TEMPLATE_HEADERS
from apps.core.models import ImportJob
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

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

# Column indexes into TEMPLATE_HEADERS / VALID_ROW.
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


def _write_workbook_to_temp(rows):
    """Write rows to a temp .xlsx with a 'Products' sheet; return the path."""
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(TEMPLATE_HEADERS)
    for row in rows:
        ws.append(row)
    wb.save(path)
    wb.close()
    return path


def _owner_client():
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = User.objects.create_user(username="import_owner", password="SecurePass123!")
    client = APIClient()
    client.force_authenticate(user)
    return client


def _upload_file(client, path):
    with open(path, "rb") as fh:
        return client.post("/api/v1/import/products/validate/", {"file": fh}, format="multipart")


def _counts():
    return {
        "company": Company.objects.count(),
        "product": Product.objects.count(),
        "stock_movement": StockMovement.objects.count(),
        "import_job": ImportJob.objects.count(),
    }


class TestImportValidateAPI(TestCase):
    """Tests for POST /api/v1/import/products/validate/ (T-502)."""

    def setUp(self):
        # Approve the GST rate used by VALID_ROW so check 3 passes.
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()
        self.before = _counts()

    def test_validate_returns_401_without_token(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            client = APIClient()
            with open(path, "rb") as fh:
                response = client.post(
                    "/api/v1/import/products/validate/",
                    {"file": fh},
                    format="multipart",
                )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_validate_missing_file_returns_400(self):
        response = self.client.post("/api/v1/import/products/validate/", {}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_validate_get_returns_405(self):
        response = self.client.get("/api/v1/import/products/validate/")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    # ---- Check 1: column headers match template ----
    def test_check1_valid_headers_creates_validated_job(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["total_rows"], 1)
        self.assertEqual(data["valid_rows"], 1)
        self.assertEqual(data["error_rows"], 0)
        self.assertEqual(data["not_billing_ready_count"], 0)
        self.assertEqual(len(data["new_products"]), 1)
        self.assertEqual(data["new_products"][0]["product_code"], "BGR-WM-P1-20L")
        self.assertEqual(len(data["errors"]), 0)
        self.assertEqual(data["job_id"], ImportJob.objects.latest("created_at").id)

    def test_check1_wrong_headers_creates_failed_job(self):
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = "Products"
            ws.append(["product_code", "company", "wrong"])
            ws.append(["C1", "Berger", "X"])
            wb.save(path)
            wb.close()
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertEqual(data["total_rows"], 0)
        self.assertEqual(data["valid_rows"], 0)
        self.assertEqual(data["error_rows"], 1)
        self.assertEqual(len(data["errors"]), 1)
        self.assertIn("file", data["errors"][0]["errors"])

    # ---- Check 2: required columns / numerics / pack_size / pack_unit ----
    def test_check2_valid_row_passes(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["valid_rows"], 1)
        self.assertEqual(data["error_rows"], 0)

    def test_check2_missing_required_product_code_fails(self):
        bad = list(VALID_ROW)
        bad[COL_PRODUCT_CODE] = ""
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertEqual(data["error_rows"], 1)
        self.assertEqual(data["errors"][0]["row"], 2)
        self.assertIn("product_code", data["errors"][0]["errors"])

    def test_check2_pack_size_not_positive_fails(self):
        bad = list(VALID_ROW)
        bad[COL_PACK_SIZE] = 0
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertIn("pack_size", data["errors"][0]["errors"])

    def test_check2_invalid_pack_unit_fails(self):
        bad = list(VALID_ROW)
        bad[COL_PACK_UNIT] = "XLTR"
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertIn("pack_unit", data["errors"][0]["errors"])

    # ---- Check 3: gst_rate must be an approved active rate ----
    def test_check3_approved_gst_rate_passes(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["error_rows"], 0)

    def test_check3_unapproved_gst_rate_fails(self):
        bad = list(VALID_ROW)
        bad[COL_GST_RATE] = "99.99"  # not approved
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertEqual(data["error_rows"], 1)
        self.assertIn("gst_rate", data["errors"][0]["errors"])
        msg = " ".join(data["errors"][0]["errors"]["gst_rate"])
        self.assertIn("not an approved active rate", msg)

    def test_check3_blank_gst_rate_passes_but_not_billing_ready(self):
        bad = list(VALID_ROW)
        bad[COL_GST_RATE] = None
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["error_rows"], 0)
        self.assertEqual(data["not_billing_ready_count"], 1)

    # ---- Check 4: buying_price required when opening_qty > 0 ----
    def test_check4_buying_price_required_when_opening_qty(self):
        bad = list(VALID_ROW)
        bad[COL_OPENING_QTY] = 5
        bad[COL_BUYING_PRICE] = None
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertIn("buying_price", data["errors"][0]["errors"])

    def test_check4_buying_price_present_when_opening_qty_passes(self):
        good = list(VALID_ROW)
        good[COL_OPENING_QTY] = 5
        good[COL_BUYING_PRICE] = "3000"
        path = _write_workbook_to_temp([good])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["error_rows"], 0)

    # ---- Check 5: product_code format, uniqueness, vs DB ----
    def test_check5_invalid_product_code_format_fails(self):
        bad = list(VALID_ROW)
        bad[COL_PRODUCT_CODE] = "invalid code!"  # spaces + special chars
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertIn("product_code", data["errors"][0]["errors"])

    def test_check5_duplicate_product_code_within_file_fails(self):
        path = _write_workbook_to_temp([VALID_ROW, list(VALID_ROW)])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertEqual(data["error_rows"], 1)
        self.assertEqual(data["errors"][0]["row"], 3)
        self.assertIn("product_code", data["errors"][0]["errors"])

    def test_check5_new_product_code_goes_to_new_products(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(len(data["new_products"]), 1)
        self.assertEqual(len(data["updated_products"]), 0)
        self.assertEqual(data["new_products"][0]["product_code"], "BGR-WM-P1-20L")

    def test_check5_product_code_used_by_different_item_fails(self):
        # Existing product with same code but different item identity.
        company = make_company(name="Berger")
        Product.objects.create(
            product_code="BGR-WM-P1-20L",
            company=company,
            product_type="DifferentType",
            pack_size=10,
            pack_unit="LTR",
        )
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_FAILED)
        self.assertEqual(data["error_rows"], 1)
        self.assertIn("product_code", data["errors"][0]["errors"])
        msg = " ".join(data["errors"][0]["errors"]["product_code"])
        self.assertIn("different item", msg)

    def test_check5_existing_product_same_identity_goes_to_updated_products(self):
        company = make_company(name="Berger")
        Product.objects.create(
            product_code="BGR-WM-P1-20L",
            company=company,
            product_type="Walmasta",
            pack_size=20,
            pack_unit="LTR",
            selling_price=3400,
        )
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(len(data["updated_products"]), 1)
        self.assertEqual(len(data["new_products"]), 0)
        self.assertEqual(data["updated_products"][0]["product_code"], "BGR-WM-P1-20L")

    # ---- Check 6: duplicate-variant warning ----
    def test_check6_no_duplicate_variant_no_warning(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(len(data["warnings"]), 0)

    def test_check6_duplicate_variant_warning(self):
        # Same normalised item identity, different product code.
        row2 = list(VALID_ROW)
        row2[COL_PRODUCT_CODE] = "BGR-WM-P1-20L-DUP"
        row2[COL_PACK_SIZE] = 20
        path = _write_workbook_to_temp([VALID_ROW, row2])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        variant_warnings = [w for w in data["warnings"] if "variant" in w.get("message", "")]
        self.assertGreaterEqual(len(variant_warnings), 1)

    def test_check6_duplicate_variant_against_db_warning(self):
        # Existing DB product with same normalised item identity but different code.
        company = make_company(name="Berger")
        Product.objects.create(
            product_code="BGR-WM-P1-EXIST",
            company=company,
            product_type="Walmasta",
            sub_type="P1",
            pack_size=20,
            pack_unit="LTR",
            selling_price=3400,
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        # File row: different product code, same item identity -> variant warning.
        row2 = list(VALID_ROW)
        row2[COL_PRODUCT_CODE] = "BGR-WM-P1-20L-DUP"
        row2[COL_SUB_TYPE] = "P1"
        path = _write_workbook_to_temp([row2])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        variant_warnings = [w for w in data["warnings"] if "variant" in w.get("message", "")]
        self.assertGreaterEqual(len(variant_warnings), 1)

    # ---- Check 7: selling below buying warning ----
    def test_check7_selling_below_buying_warning(self):
        bad = list(VALID_ROW)
        bad[COL_BUYING_PRICE] = "4000"
        bad[COL_SELLING_PRICE] = "3400"
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        cost_warnings = [w for w in data["warnings"] if w.get("field") == "selling_price"]
        self.assertGreaterEqual(len(cost_warnings), 1)

    def test_check7_selling_at_or_above_buying_no_warning(self):
        good = list(VALID_ROW)
        good[COL_BUYING_PRICE] = "3000"
        good[COL_SELLING_PRICE] = "3400"
        path = _write_workbook_to_temp([good])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        data = response.json()
        cost_warnings = [w for w in data["warnings"] if w.get("field") == "selling_price"]
        self.assertEqual(len(cost_warnings), 0)

    # ---- Check 8: spelling-variant warning ----
    def test_check8_no_spelling_variant_no_warning(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        data = response.json()
        spelling_warnings = [w for w in data["warnings"] if "spacing" in w.get("message", "")]
        self.assertEqual(len(spelling_warnings), 0)

    def test_check8_company_spelling_variant_warning(self):
        # Existing DB company "Berger" but file uses "berger ".
        make_company(name="Berger")
        bad = list(VALID_ROW)
        bad[COL_COMPANY] = "berger "
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        spelling_warnings = [w for w in data["warnings"] if "spacing" in w.get("message", "")]
        self.assertGreaterEqual(len(spelling_warnings), 1)

    # ---- Check 9: not_billing_ready_count ----
    def test_check9_not_billing_ready_count(self):
        # Row missing selling_price -> not billing ready.
        bad = list(VALID_ROW)
        bad[COL_SELLING_PRICE] = None
        path = _write_workbook_to_temp([bad])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["not_billing_ready_count"], 1)

    def test_check9_billing_ready_count_zero(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        data = response.json()
        self.assertEqual(data["not_billing_ready_count"], 0)

    # ---- Check 10: preview response shape + nothing saved ----
    def test_check10_response_shape(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        for key in (
            "job_id",
            "status",
            "total_rows",
            "valid_rows",
            "error_rows",
            "not_billing_ready_count",
            "new_products",
            "updated_products",
            "new_companies",
            "rows",
            "errors",
            "warnings",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["status"], ImportJob.STATUS_VALIDATED)
        self.assertEqual(data["new_companies"], ["Berger"])

    def test_check10_nothing_saved_except_import_job(self):
        path = _write_workbook_to_temp([VALID_ROW])
        try:
            response = _upload_file(self.client, path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        after = _counts()
        # Only an ImportJob row may be added.
        self.assertEqual(after["company"], self.before["company"])
        self.assertEqual(after["product"], self.before["product"])
        self.assertEqual(after["stock_movement"], self.before["stock_movement"])
        self.assertEqual(after["import_job"], self.before["import_job"] + 1)
