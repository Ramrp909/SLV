"""API tests for the product import commit endpoint (T-503).

Tests exercise the HTTP layer for POST /api/v1/import/products/commit/
and the commit service (blueprint s15.8 section "What the import does on
confirm"). Pure validation logic remains covered by T-501/T-502 tests.

Every check has both a passing test and a failing/edge-case test.
A dedicated test proves stock quantity of existing products is never
overwritten and that opening stock movements go through StockService.
"""

import os
import tempfile
from datetime import date
from decimal import Decimal

import pytest
from django.test import TestCase
from openpyxl import Workbook
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import (
    approve_gst_rate,
    give_opening_stock,
    make_company,
)

from apps.catalog.models import Company, Product
from apps.core.import_pipeline import TEMPLATE_HEADERS, create_import_job
from apps.core.models import AuditLog, ImportJob
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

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

COMMIT_URL = "/api/v1/import/products/commit/"


def _write_workbook_to_temp(rows):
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


def _row_from_excel_row(excel_row):
    """Convert an Excel row (list) to a clean row dict as returned by validate."""
    return {
        "product_code": excel_row[COL_PRODUCT_CODE],
        "company": excel_row[COL_COMPANY],
        "category": excel_row[COL_CATEGORY],
        "product_type": excel_row[COL_PRODUCT_TYPE],
        "sub_type": excel_row[COL_SUB_TYPE],
        "sub_sub_type": excel_row[COL_SUB_SUB_TYPE],
        "pack_size": str(excel_row[COL_PACK_SIZE]),
        "pack_unit": excel_row[COL_PACK_UNIT],
        "opening_qty": (
            str(excel_row[COL_OPENING_QTY]) if excel_row[COL_OPENING_QTY] is not None else None
        ),
        "buying_price": (
            str(excel_row[COL_BUYING_PRICE]) if excel_row[COL_BUYING_PRICE] is not None else None
        ),
        "selling_price": (
            str(excel_row[COL_SELLING_PRICE]) if excel_row[COL_SELLING_PRICE] is not None else None
        ),
        "gst_rate": str(excel_row[COL_GST_RATE]) if excel_row[COL_GST_RATE] is not None else None,
        "hsn_code": excel_row[COL_HSN_CODE],
        "min_stock": (
            str(excel_row[COL_MIN_STOCK]) if excel_row[COL_MIN_STOCK] is not None else None
        ),
        "track_stock": excel_row[COL_TRACK_STOCK] or "Y",
        "active": excel_row[COL_ACTIVE] or "Y",
        "description": excel_row[COL_DESCRIPTION],
    }


def _owner_client():
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = User.objects.create_user(username="commit_owner", password="SecurePass123!")
    client = APIClient()
    client.force_authenticate(user)
    return client


def _commit(client, job_id, rows, clear_blank_fields=False, key=None):
    headers = {}
    if key is not None:
        headers["HTTP_IDEMPOTENCY-KEY"] = key
    return client.post(
        COMMIT_URL,
        {
            "job_id": job_id,
            "clear_blank_fields": clear_blank_fields,
            "rows": rows,
        },
        format="json",
        **headers,
    )


def _validated_job(rows_count=1):
    """Create a VALIDATED ImportJob and return it."""
    job = create_import_job(
        entity=ImportJob.ENTITY_PRODUCTS,
        filename="test.xlsx",
        total_rows=rows_count,
        valid_rows=rows_count,
        error_rows=0,
        errors_json=[],
        status=ImportJob.STATUS_VALIDATED,
    )
    return job


def _make_product_with_stock(
    company,
    product_code,
    qty,
    unit_cost,
    min_stock=Decimal("1.000"),
    pack_size=Decimal("20"),
    pack_unit="LTR",
):
    """Create a product with opening stock via StockService (AGENTS.md Stock field rule)."""
    product = Product.objects.create(
        product_code=product_code,
        company=company,
        product_type="Walmasta",
        pack_size=pack_size,
        pack_unit=pack_unit,
        selling_price=Decimal("3000.00"),
        gst_rate=Decimal("18.00"),
        hsn_code="3208",
        min_stock=min_stock,
    )
    give_opening_stock(product, qty, unit_cost, date(2026, 1, 1))
    return product


class TestImportCommitAPI(TestCase):
    """Tests for POST /api/v1/import/products/commit/ (T-503)."""

    def setUp(self):
        approve_gst_rate("18.00", label="Standard test")
        self.client = _owner_client()
        self.row = _row_from_excel_row(VALID_ROW)

    # ---- Auth and idempotency header ----

    def test_commit_requires_idempotency_key(self):
        job = _validated_job()
        response = _commit(self.client, job.id, [self.row])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REQUIRED")

    def test_commit_invalid_idempotency_key(self):
        job = _validated_job()
        response = _commit(self.client, job.id, [self.row], key="not-a-uuid")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_INVALID")

    def test_commit_401_without_token(self):
        job = _validated_job()
        import uuid

        client = APIClient()
        response = client.post(
            COMMIT_URL,
            {"job_id": job.id, "rows": [self.row]},
            format="json",
            **{"HTTP_IDEMPOTENCY-KEY": str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_commit_get_returns_405(self):
        import uuid

        response = self.client.get(
            COMMIT_URL,
            **{"HTTP_IDEMPOTENCY-KEY": str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    # ---- Happy path: new products and companies ----

    def test_commit_creates_new_products_and_companies(self):
        job = _validated_job()
        import uuid

        response = _commit(
            self.client,
            job.id,
            [self.row],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["job_id"], job.id)
        self.assertEqual(data["status"], ImportJob.STATUS_COMMITTED)
        self.assertIsNotNone(data["committed_at"])
        self.assertEqual(data["created_companies"], 1)
        self.assertEqual(data["created_products"], 1)
        self.assertEqual(data["updated_products"], 0)
        self.assertEqual(data["created_stock_movements"], 1)

        job.refresh_from_db()
        self.assertEqual(job.status, ImportJob.STATUS_COMMITTED)
        self.assertIsNotNone(job.committed_at)

        company = Company.objects.get(name="Berger")
        product = Product.objects.get(product_code="BGR-WM-P1-20L")
        self.assertEqual(product.company, company)
        self.assertEqual(product.qty_on_hand, Decimal("4"))
        self.assertEqual(product.avg_buying_price, Decimal("3000.0000"))
        self.assertEqual(product.selling_price, Decimal("3400.00"))
        self.assertEqual(product.gst_rate, Decimal("18.00"))
        self.assertEqual(product.hsn_code, "3208")
        self.assertEqual(product.min_stock, Decimal("2.000"))

        movement = StockMovement.objects.get(product=product)
        self.assertEqual(movement.movement_type, "OPENING")
        self.assertEqual(movement.quantity, Decimal("4"))
        self.assertEqual(movement.unit_cost, Decimal("3000.0000"))

    def test_commit_multiple_rows_creates_multiple_products(self):
        job = _validated_job(rows_count=2)
        row2 = list(VALID_ROW)
        row2[COL_PRODUCT_CODE] = "BGR-WM-P1-10L"
        row2[COL_OPENING_QTY] = 0
        row2[COL_BUYING_PRICE] = None
        row2[COL_GST_RATE] = None
        row2[COL_HSN_CODE] = None
        row2[COL_SELLING_PRICE] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [self.row, _row_from_excel_row(row2)],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["created_companies"], 1)
        self.assertEqual(data["created_products"], 2)
        self.assertEqual(data["created_stock_movements"], 1)
        self.assertEqual(Product.objects.count(), 2)

    # ---- Updates to existing products ----

    def test_commit_updates_existing_product_master_data(self):
        company = make_company(name="Berger")
        existing = _make_product_with_stock(
            company, "BGR-WM-P1-20L", Decimal("10"), Decimal("3000")
        )
        job = _validated_job()
        updated_row = dict(self.row)
        updated_row["selling_price"] = "3500"
        updated_row["gst_rate"] = "18.00"
        updated_row["hsn_code"] = "3209"
        updated_row["min_stock"] = "5"
        updated_row["opening_qty"] = "0"
        updated_row["buying_price"] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [updated_row],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["updated_products"], 1)
        self.assertEqual(data["created_products"], 0)
        self.assertEqual(data["created_stock_movements"], 0)

        existing.refresh_from_db()
        self.assertEqual(existing.selling_price, Decimal("3500.00"))
        self.assertEqual(existing.hsn_code, "3209")
        self.assertEqual(existing.min_stock, Decimal("5.000"))
        # Stock quantity must NOT be overwritten by import.
        self.assertEqual(existing.qty_on_hand, Decimal("10"))

    # ---- clear_blank_fields ----

    def test_commit_does_not_overwrite_blanks_by_default(self):
        company = make_company(name="Berger")
        existing = _make_product_with_stock(
            company,
            "BGR-WM-P1-20L",
            Decimal("5"),
            Decimal("3000"),
            min_stock=Decimal("5.000"),
        )
        existing.description = "Original description"
        existing.save(update_fields=["description"])
        job = _validated_job()
        row_with_blanks = dict(self.row)
        row_with_blanks["selling_price"] = None
        row_with_blanks["hsn_code"] = None
        row_with_blanks["min_stock"] = None
        row_with_blanks["description"] = None
        row_with_blanks["opening_qty"] = "0"
        row_with_blanks["buying_price"] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [row_with_blanks],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        existing.refresh_from_db()
        # Blanks are NOT written unless clear_blank_fields is ticked.
        self.assertEqual(existing.selling_price, Decimal("3000.00"))
        self.assertEqual(existing.hsn_code, "3208")
        self.assertEqual(existing.min_stock, Decimal("5.000"))
        self.assertEqual(existing.description, "Original description")

    def test_commit_clears_blanks_when_ticked(self):
        company = make_company(name="Berger")
        existing = _make_product_with_stock(
            company,
            "BGR-WM-P1-20L",
            Decimal("5"),
            Decimal("3000"),
            min_stock=Decimal("5.000"),
        )
        existing.description = "Original description"
        existing.save(update_fields=["description"])
        job = _validated_job()
        row_with_blanks = dict(self.row)
        row_with_blanks["selling_price"] = None
        row_with_blanks["hsn_code"] = None
        row_with_blanks["min_stock"] = None
        row_with_blanks["description"] = None
        row_with_blanks["opening_qty"] = "0"
        row_with_blanks["buying_price"] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [row_with_blanks],
            clear_blank_fields=True,
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        existing.refresh_from_db()
        self.assertIsNone(existing.selling_price)
        self.assertIsNone(existing.hsn_code)
        self.assertIsNone(existing.min_stock)
        self.assertIsNone(existing.description)

    # ---- Idempotency ----

    def test_commit_idempotent_same_key_returns_replayed_result(self):
        job = _validated_job()
        key = "550e8400-e29b-41d4-a716-446655440001"

        response1 = _commit(self.client, job.id, [self.row], key=key)
        self.assertEqual(response1.status_code, status.HTTP_200_OK)
        self.assertNotIn("Idempotent-Replayed", response1)

        response2 = _commit(self.client, job.id, [self.row], key=key)
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        self.assertEqual(response2["Idempotent-Replayed"], "true")
        self.assertEqual(response2.json(), response1.json())

        # No duplicate data created.
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(StockMovement.objects.count(), 1)
        job.refresh_from_db()
        self.assertEqual(job.status, ImportJob.STATUS_COMMITTED)

    def test_commit_idempotent_different_payload_same_key_rejected(self):
        job = _validated_job()
        key = "550e8400-e29b-41d4-a716-446655440002"

        _commit(self.client, job.id, [self.row], key=key)
        row2 = dict(self.row)
        row2["selling_price"] = "4000"
        response = _commit(self.client, job.id, [row2], key=key)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REUSED")

    # ---- Job status transitions ----

    def test_commit_fails_if_job_already_committed(self):
        job = create_import_job(
            entity=ImportJob.ENTITY_PRODUCTS,
            filename="test.xlsx",
            total_rows=1,
            valid_rows=1,
            error_rows=0,
            errors_json=[],
            status=ImportJob.STATUS_COMMITTED,
        )
        import uuid

        response = _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(response.json()["code"], ("VALIDATION_ERROR", "IMPORT_JOB_NOT_VALIDATED"))

    def test_commit_fails_if_job_failed(self):
        job = create_import_job(
            entity=ImportJob.ENTITY_PRODUCTS,
            filename="test.xlsx",
            total_rows=1,
            valid_rows=0,
            error_rows=1,
            errors_json=[{}],
            status=ImportJob.STATUS_FAILED,
        )
        import uuid

        response = _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_commit_fails_if_job_not_found(self):
        import uuid

        response = _commit(self.client, 99999, [self.row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_commit_already_committed_with_new_key_returns_400(self):
        """Already-committed job re-run with a new Idempotency-Key: 400, zero rows."""
        job = create_import_job(
            entity=ImportJob.ENTITY_PRODUCTS,
            filename="test.xlsx",
            total_rows=1,
            valid_rows=1,
            error_rows=0,
            errors_json=[],
            status=ImportJob.STATUS_COMMITTED,
        )
        import uuid

        response = _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Zero rows created/committed.
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)

    # ---- Opening stock rules ----

    def test_commit_opening_stock_only_for_new_products(self):
        company = make_company(name="Berger")
        existing = _make_product_with_stock(
            company, "BGR-WM-P1-20L", Decimal("10"), Decimal("3000")
        )
        job = _validated_job()
        row_with_opening = dict(self.row)
        row_with_opening["opening_qty"] = "5"
        row_with_opening["buying_price"] = "3000"
        import uuid

        response = _commit(
            self.client,
            job.id,
            [row_with_opening],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        existing.refresh_from_db()
        # Stock quantity of existing product must NOT change; no new movement
        # is created for an existing product. The 1 movement is from setup.
        self.assertEqual(existing.qty_on_hand, Decimal("10"))
        self.assertEqual(StockMovement.objects.count(), 1)

    # ---- GST validation ----

    def test_commit_rejects_unapproved_gst_rate(self):
        job = _validated_job()
        row_bad_gst = dict(self.row)
        row_bad_gst["gst_rate"] = "99.99"
        import uuid

        response = _commit(self.client, job.id, [row_bad_gst], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "GST_RATE_NOT_APPROVED")

    # ---- Buying price required when opening_qty > 0 ----

    def test_commit_requires_buying_price_when_opening_qty(self):
        job = _validated_job()
        row_no_buying = dict(self.row)
        row_no_buying["opening_qty"] = "5"
        row_no_buying["buying_price"] = None
        import uuid

        response = _commit(self.client, job.id, [row_no_buying], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ---- Rollback on one bad row ----

    def test_commit_rollback_on_one_bad_row(self):
        """2-row commit where row 2 fails: assert 400 and zero persisted changes."""
        job = _validated_job(rows_count=2)
        row_bad_gst = dict(self.row)
        row_bad_gst["product_code"] = "BAD-GST-001"
        row_bad_gst["gst_rate"] = "99.99"
        import uuid

        companies_before = Company.objects.count()
        products_before = Product.objects.count()
        movements_before = StockMovement.objects.count()
        audits_before = AuditLog.objects.count()

        response = _commit(
            self.client,
            job.id,
            [self.row, row_bad_gst],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "GST_RATE_NOT_APPROVED")

        # Nothing persisted.
        self.assertEqual(Company.objects.count(), companies_before)
        self.assertEqual(Product.objects.count(), products_before)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertEqual(AuditLog.objects.count(), audits_before)

        # Job status remains VALIDATED.
        job.refresh_from_db()
        self.assertEqual(job.status, ImportJob.STATUS_VALIDATED)

    def test_commit_rollback_on_missing_buying_price(self):
        """Row with opening_qty but no buying_price rolls back everything."""
        job = _validated_job(rows_count=2)
        row_no_buying = dict(self.row)
        row_no_buying["product_code"] = "NO-BUY-001"
        row_no_buying["opening_qty"] = "5"
        row_no_buying["buying_price"] = None
        import uuid

        companies_before = Company.objects.count()
        products_before = Product.objects.count()
        movements_before = StockMovement.objects.count()

        response = _commit(
            self.client,
            job.id,
            [self.row, row_no_buying],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Company.objects.count(), companies_before)
        self.assertEqual(Product.objects.count(), products_before)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        job.refresh_from_db()
        self.assertEqual(job.status, ImportJob.STATUS_VALIDATED)

    # ---- Pack change rejected on existing product with stock history ----

    def test_commit_pack_change_rejected_on_product_with_stock_history(self):
        company = make_company(name="Berger")
        existing = _make_product_with_stock(
            company,
            "BGR-WM-P1-20L",
            Decimal("10"),
            Decimal("3000"),
            pack_size=Decimal("20"),
            pack_unit="LTR",
        )
        job = _validated_job()
        row = dict(self.row)
        row["pack_size"] = "10"  # changing pack_size on product with stock history
        row["opening_qty"] = "0"
        row["buying_price"] = None
        import uuid

        response = _commit(self.client, job.id, [row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "PACK_CHANGE_NOT_ALLOWED")
        # Product untouched.
        existing.refresh_from_db()
        self.assertEqual(existing.pack_size, Decimal("20"))
        self.assertEqual(existing.pack_unit, "LTR")

    def test_commit_pack_change_allowed_on_product_without_stock_history(self):
        """Pack change on a product WITHOUT stock history is allowed."""
        company = make_company(name="Berger")
        product = Product.objects.create(
            product_code="BGR-WM-P1-20L",
            company=company,
            product_type="Walmasta",
            pack_size=Decimal("20"),
            pack_unit="LTR",
            selling_price=Decimal("3000.00"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        job = _validated_job()
        row = dict(self.row)
        row["pack_size"] = "10"
        row["pack_unit"] = "ML"
        row["opening_qty"] = "0"
        row["buying_price"] = None
        import uuid

        response = _commit(self.client, job.id, [row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        product.refresh_from_db()
        self.assertEqual(product.pack_size, Decimal("10"))
        self.assertEqual(product.pack_unit, "ML")

    # ---- Duplicate product code within rows ----

    def test_commit_rejects_duplicate_product_code_within_rows(self):
        job = _validated_job(rows_count=2)
        row2 = dict(self.row)
        row2["product_code"] = "BGR-WM-P1-20L"  # same code as row 1
        row2["opening_qty"] = "0"
        row2["buying_price"] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [self.row, row2],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ---- Case/space company deduplication ----

    def test_commit_deduplicates_companies_by_case_and_space(self):
        """\"Berger\" and \"berger \" in the same batch resolve to one Company."""
        job = _validated_job(rows_count=2)
        row2 = dict(self.row)
        row2["product_code"] = "BGR-WM-P1-10L"
        row2["company"] = "berger "  # different case + trailing space
        row2["opening_qty"] = "0"
        row2["buying_price"] = None
        row2["gst_rate"] = "18.00"
        import uuid

        response = _commit(
            self.client,
            job.id,
            [self.row, row2],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["created_companies"], 1)
        self.assertEqual(data["created_products"], 2)
        self.assertEqual(Company.objects.filter(name__iexact="berger").count(), 1)

    # ---- Audit ----

    def test_commit_writes_audit_entries(self):
        job = _validated_job()
        import uuid

        before = AuditLog.objects.count()
        _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        after = AuditLog.objects.count()
        self.assertGreater(after, before)

    def test_commit_audit_records_job_commit(self):
        job = _validated_job()
        import uuid

        _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        commit_audit = AuditLog.objects.filter(
            action="import.committed",
            entity_type="ImportJob",
            entity_id=str(job.id),
        )
        self.assertTrue(commit_audit.exists())

    def test_commit_audit_records_company_created(self):
        job = _validated_job()
        import uuid

        _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        company_audit = AuditLog.objects.filter(
            action="company.created",
            entity_type="Company",
        )
        self.assertTrue(company_audit.exists())

    def test_commit_audit_records_product_created(self):
        job = _validated_job()
        import uuid

        _commit(self.client, job.id, [self.row], key=str(uuid.uuid4()))
        product_audit = AuditLog.objects.filter(
            action="product.created",
            entity_type="Product",
        )
        self.assertTrue(product_audit.exists())

    # ---- End-to-end: sample rows validate → commit ----

    def test_commit_end_to_end_stock_value(self):
        """End-to-end: new product + opening stock; verify qty_on_hand,
        avg_buying_price, and stock value = qty_on_hand * avg_buying_price."""
        job = _validated_job()
        import uuid

        response = _commit(
            self.client,
            job.id,
            [self.row],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["created_stock_movements"], 1)

        product = Product.objects.get(product_code="BGR-WM-P1-20L")
        self.assertEqual(product.qty_on_hand, Decimal("4"))
        self.assertEqual(product.avg_buying_price, Decimal("3000.0000"))
        expected_value = product.qty_on_hand * product.avg_buying_price
        self.assertEqual(expected_value, Decimal("12000.00000"))

    # ---- Regression: company dedup & mix of new/existing ----

    def test_commit_creates_multiple_distinct_companies_and_existing_mix(self):
        """Batch with Row 1 new "Asian Paints", Row 2 new "Nerolac", Row 3
        existing "Berger": both new companies created with exact names,
        each linked to its respective product; existing company reused."""
        existing_company = make_company(name="Berger")
        existing = _make_product_with_stock(
            existing_company, "BER-EXIST-001", Decimal("5"), Decimal("3000")
        )
        job = _validated_job(rows_count=3)
        row_new1 = dict(self.row)
        row_new1["product_code"] = "ASI-INT-001"
        row_new1["company"] = "Asian Paints"
        row_new1["opening_qty"] = "0"
        row_new1["buying_price"] = None
        row_new2 = dict(self.row)
        row_new2["product_code"] = "NER-EXT-001"
        row_new2["company"] = "Nerolac"
        row_new2["opening_qty"] = "0"
        row_new2["buying_price"] = None
        row_existing = dict(self.row)
        row_existing["product_code"] = "BER-EXIST-001"
        row_existing["company"] = "Berger"
        row_existing["selling_price"] = "3600"
        row_existing["opening_qty"] = "0"
        row_existing["buying_price"] = None
        import uuid

        response = _commit(
            self.client,
            job.id,
            [row_new1, row_new2, row_existing],
            key=str(uuid.uuid4()),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["created_companies"], 2)
        self.assertEqual(data["created_products"], 2)
        self.assertEqual(data["updated_products"], 1)

        asian = Company.objects.get(name="Asian Paints")
        nerolac = Company.objects.get(name="Nerolac")
        self.assertEqual(Company.objects.filter(name__iexact="berger").count(), 1)
        self.assertEqual(Company.objects.count(), 3)

        p1 = Product.objects.get(product_code="ASI-INT-001")
        p2 = Product.objects.get(product_code="NER-EXT-001")
        self.assertEqual(p1.company, asian)
        self.assertEqual(p2.company, nerolac)

        existing.refresh_from_db()
        self.assertEqual(existing.selling_price, Decimal("3600.00"))
        self.assertEqual(existing.qty_on_hand, Decimal("5"))

    def test_commit_update_rejects_invalid_hsn_code_via_full_clean(self):
        """Update an existing product with invalid hsn_code: 400 VALIDATION_ERROR
        and the existing hsn_code must not change."""
        company = make_company(name="Berger")
        existing = _make_product_with_stock(company, "BGR-WM-P1-20L", Decimal("5"), Decimal("3000"))
        job = _validated_job()
        row = dict(self.row)
        row["hsn_code"] = "BADHSN"
        row["opening_qty"] = "0"
        row["buying_price"] = None
        import uuid

        response = _commit(self.client, job.id, [row], key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

        existing.refresh_from_db()
        self.assertEqual(existing.hsn_code, "3208")
