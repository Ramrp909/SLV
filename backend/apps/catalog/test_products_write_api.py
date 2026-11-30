from decimal import Decimal
from unittest.mock import patch

import pytest
from common.errors import (
    DUPLICATE_PRODUCT_CODE,
    GST_RATE_NOT_APPROVED,
    PACK_CHANGE_NOT_ALLOWED,
    VALIDATION_ERROR,
)
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_catalog import (
    LIST_URL,
    LOOKUP_URL,
    SUGGEST_URL,
    _activate_url,
    _auth_client,
    _company,
    _deactivate_url,
    _detail_url,
    _EmptyQuerySet,
    _gst_rate,
    _product,
)

from apps.catalog.models import PackUnit, Product
from apps.catalog.services import (
    has_stock_history,
)
from apps.core.models import AuditLog

pytestmark = pytest.mark.api


class TestProductAuth(TestCase):
    """401 without a token for every endpoint and verb."""

    def setUp(self):
        self.client = APIClient()
        self.product = _product()

    def test_endpoints_require_authentication(self):
        cases = [
            ("GET", LIST_URL, None),
            (
                "POST",
                LIST_URL,
                {
                    "product_code": "X-1",
                    "company": _company().id,
                    "product_type": "T",
                    "pack_size": Decimal("1"),
                    "pack_unit": PackUnit.PCS,
                },
            ),
            ("GET", _detail_url(self.product.id), None),
            ("PUT", _detail_url(self.product.id), {"product_code": "X-2"}),
            ("PATCH", _detail_url(self.product.id), {"product_code": "X-2"}),
            ("DELETE", _detail_url(self.product.id), None),
            ("POST", _deactivate_url(self.product.id), None),
            ("POST", _activate_url(self.product.id), None),
            ("GET", LOOKUP_URL, {"code": self.product.product_code}),
            ("GET", LOOKUP_URL, {"q": "wm"}),
            ("GET", SUGGEST_URL, {"field": "product_type", "q": "wm"}),
        ]
        for method, url, payload in cases:
            func = getattr(self.client, method.lower())
            response = func(url, payload, format="json") if payload else func(url)
            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
                f"{method} {url} returned {response.status_code}: {response.content}",
            )


class TestProductCreate(TestCase):
    """POST /api/v1/products/"""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        _gst_rate("5.00", "Low", False)

    def test_create_with_only_five_fields(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "BGR-WM-P1-20L",
                "company": company.id,
                "product_type": "Walmasta",
                "pack_size": "20",
                "pack_unit": "LTR",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["product_code"], "BGR-WM-P1-20L")
        self.assertEqual(data["company"], company.id)
        self.assertEqual(data["company_name"], "Berger")
        self.assertFalse(data["billing_ready"])
        self.assertEqual(data["missing_for_billing"], ["selling_price", "gst_rate", "hsn_code"])
        self.assertEqual(Decimal(data["qty_on_hand"]), Decimal("0"))
        self.assertTrue(data["is_active"])
        self.assertTrue(data["track_stock"])
        self.assertEqual(data["custom_fields"], {})
        product = Product.objects.get(pk=data["id"])
        self.assertEqual(product.product_code, "BGR-WM-P1-20L")
        # one product.created audit entry
        self.assertEqual(AuditLog.objects.filter(action="product.created").count(), 1)

    def test_create_with_all_fields(self):
        company = _company()
        _gst_rate("18.00", "Standard", True)
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "BGR-WM-P1-20L",
                "company": company.id,
                "category": "Interiors",
                "product_type": "Walmasta",
                "sub_type": "P1",
                "sub_sub_type": "Gloss",
                "description": "A paint",
                "pack_size": "20",
                "pack_unit": "LTR",
                "selling_price": "450.00",
                "gst_rate": "18.00",
                "hsn_code": "3208",
                "min_stock": "5",
                "allow_fractional_qty": False,
                "track_stock": True,
                "custom_fields": {"finish": "matt"},
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["selling_price"], "450.00")
        self.assertEqual(data["gst_rate"], "18.00")
        self.assertEqual(data["hsn_code"], "3208")
        self.assertTrue(data["billing_ready"])
        self.assertEqual(data["missing_for_billing"], [])
        self.assertEqual(data["custom_fields"], {"finish": "matt"})

    def test_code_trimmed_and_uppercased_in_response(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": " bgr-wm-p1-20l ",
                "company": company.id,
                "product_type": "Walmasta",
                "pack_size": "20",
                "pack_unit": "LTR",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.json()["product_code"], "BGR-WM-P1-20L")

    def test_duplicate_code_differing_by_case_rejected(self):
        _product(product_code="BGR-WM-20L")
        company = _company(name="Beta")
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "bgr-wm-20l",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], DUPLICATE_PRODUCT_CODE)
        self.assertIn("product_code", data["fields"])

    def test_duplicate_code_database_constraint_mapping(self):
        """Pre-create via bulk_create so only the DB unique constraint catches the duplicate."""
        _product(product_code="DUP-20L")
        company = _company(name="Gamma")
        # Simulate a race: bypass the application-level existence check so only
        # the database unique constraint fires.
        with patch.object(Product.objects, "filter", return_value=_EmptyQuerySet()):
            response = self.client.post(
                LIST_URL,
                {
                    "product_code": "dup-20l",
                    "company": company.id,
                    "product_type": "T",
                    "pack_size": "1",
                    "pack_unit": "PCS",
                },
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], DUPLICATE_PRODUCT_CODE)
        self.assertIn("product_code", data["fields"])

    def test_invalid_code_characters_rejected(self):
        company = _company()
        for code in ("BGR WM", "BGR.WM", "BGR_WM", "BGR@WM"):
            with self.subTest(code=code):
                response = self.client.post(
                    LIST_URL,
                    {
                        "product_code": code,
                        "company": company.id,
                        "product_type": "T",
                        "pack_size": "1",
                        "pack_unit": "PCS",
                    },
                    format="json",
                )
                self.assertEqual(
                    response.status_code, status.HTTP_400_BAD_REQUEST, response.content
                )
                self.assertEqual(response.json()["code"], VALIDATION_ERROR)
                self.assertIn("product_code", response.json()["fields"])

    def test_41_character_code_rejected(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "A" * 41,
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], VALIDATION_ERROR)
        self.assertIn("product_code", response.json()["fields"])

    def test_non_approved_gst_rate_rejected_on_field(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "GST-1",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "gst_rate": "99.99",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], GST_RATE_NOT_APPROVED)
        self.assertEqual(data["fields"], {"gst_rate": data["fields"]["gst_rate"]})

    def test_deactivated_gst_rate_rejected_on_set(self):
        _gst_rate("5.00", "Low", False)
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "GST-2",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "gst_rate": "5.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], GST_RATE_NOT_APPROVED)

    def test_seeded_zero_rate_accepted(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "GST-3",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "gst_rate": "0.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)

    def test_two_errors_at_once_give_validation_error_with_both_fields(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "BAD WM",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "gst_rate": "99.99",
                "qty_on_hand": "5",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], VALIDATION_ERROR)
        self.assertIn("gst_rate", data["fields"])
        self.assertIn("qty_on_hand", data["fields"])

    def test_stock_fields_rejected_on_create(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "STK-1",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "qty_on_hand": "5",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(
            response.json()["fields"]["qty_on_hand"],
            "read-only: stock changes only through stock operations",
        )

    def test_custom_fields_must_be_dict(self):
        company = _company()
        response = self.client.post(
            LIST_URL,
            {
                "product_code": "CF-1",
                "company": company.id,
                "product_type": "T",
                "pack_size": "1",
                "pack_unit": "PCS",
                "custom_fields": ["a", "b"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], VALIDATION_ERROR)
        self.assertIn("custom_fields", response.json()["fields"])


class TestProductDetail(TestCase):
    """GET/PUT/PATCH /api/v1/products/{id}/"""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        self.product = _product()

    def test_get_detail(self):
        response = self.client.get(_detail_url(self.product.id))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["product_code"], self.product.product_code)
        self.assertEqual(data["company_name"], self.product.company.name)
        self.assertFalse(data["billing_ready"])

    def test_put_full_update(self):
        _gst_rate("12.00", "Twelve", True)
        response = self.client.put(
            _detail_url(self.product.id),
            {
                "product_code": "NEW-CODE",
                "company": self.product.company_id,
                "category": "Interiors",
                "product_type": "Bison",
                "pack_size": "10",
                "pack_unit": "LTR",
                "selling_price": "450.00",
                "gst_rate": "12.00",
                "hsn_code": "3208",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["product_code"], "NEW-CODE")
        self.assertEqual(data["product_type"], "Bison")
        self.assertEqual(data["selling_price"], "450.00")
        self.assertTrue(data["billing_ready"])

    def test_patch_partial_update(self):
        response = self.client.patch(
            _detail_url(self.product.id),
            {
                "product_type": "Bison ",
                "selling_price": "100.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["product_type"], "Bison")
        self.assertEqual(response.json()["selling_price"], "100.00")

    def test_patch_no_changes_writes_no_audit_entry(self):
        before = AuditLog.objects.count()
        response = self.client.patch(_detail_url(self.product.id), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_gst_rate_hsn_price_change_shows_in_before_after(self):
        _gst_rate("12.00", "Twelve", True)
        company = _company(name="Co")
        product = _product(company=company, product_code="AUD-1")
        response = self.client.patch(
            _detail_url(product.id),
            {
                "selling_price": "200.00",
                "gst_rate": "12.00",
                "hsn_code": "3208",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        entry = AuditLog.objects.filter(action="product.updated").order_by("-id").first()
        self.assertIsNotNone(entry)
        self.assertIn("selling_price", entry.before_json)
        self.assertIn("selling_price", entry.after_json)
        self.assertIn("gst_rate", entry.before_json)
        self.assertIn("hsn_code", entry.after_json)
        self.assertEqual(entry.after_json["selling_price"], "200.00")
        self.assertEqual(entry.after_json["gst_rate"], "12.00")
        self.assertEqual(entry.after_json["hsn_code"], "3208")

    def test_deactivated_rate_product_can_still_edit_other_fields(self):
        _gst_rate("5.00", "Low", False)
        company = _company(name="Co")
        product = _product(company=company, product_code="RATE-1", gst_rate=Decimal("5.00"))
        product.refresh_from_db()
        response = self.client.patch(
            _detail_url(product.id), {"product_type": "Renamed"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["product_type"], "Renamed")

    def test_stock_fields_rejected_on_put_and_patch(self):
        for method in ("put", "patch"):
            with self.subTest(method=method):
                func = getattr(self.client, method)
                response = func(
                    _detail_url(self.product.id),
                    {
                        "product_code": self.product.product_code,
                        "company": self.product.company_id,
                        "product_type": "T",
                        "pack_size": "1",
                        "pack_unit": "PCS",
                        "avg_buying_price": "10",
                    },
                    format="json",
                )
                self.assertEqual(
                    response.status_code, status.HTTP_400_BAD_REQUEST, response.content
                )
                self.assertIn("avg_buying_price", response.json()["fields"])

    def test_detail_not_found(self):
        response = self.client.get("/api/v1/products/999999/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_not_allowed(self):
        response = self.client.delete(_detail_url(self.product.id))
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        data = response.json()
        self.assertEqual(data["code"], "METHOD_NOT_ALLOWED")
        self.assertTrue(Product.objects.filter(pk=self.product.id).exists())


class TestProductPackChange(TestCase):
    """pack_size / pack_unit cannot change once the product has stock history."""

    def setUp(self):
        self.client = _auth_client()

    def test_change_rejected_when_stock_history(self):
        company = _company()
        product = _product(company=company, product_code="PACK-1")
        # simulates stock history; the stock engine writes this field in production
        Product.objects.filter(pk=product.pk).update(qty_on_hand=Decimal("5"))
        product.refresh_from_db()
        self.assertTrue(has_stock_history(product))
        response = self.client.patch(_detail_url(product.id), {"pack_size": "10"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], PACK_CHANGE_NOT_ALLOWED)
        self.assertIn("pack_size", data["fields"])

    def test_change_rejected_when_avg_buying_price_set(self):
        company = _company()
        product = _product(company=company, product_code="PACK-2")
        # simulates stock history; the stock engine writes this field in production
        Product.objects.filter(pk=product.pk).update(avg_buying_price=Decimal("100"))
        product.refresh_from_db()
        self.assertTrue(has_stock_history(product))
        response = self.client.patch(_detail_url(product.id), {"pack_unit": "ML"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], PACK_CHANGE_NOT_ALLOWED)
        self.assertIn("pack_unit", response.json()["fields"])

    def test_change_allowed_when_no_stock_history(self):
        company = _company()
        product = _product(company=company, product_code="PACK-3")
        self.assertFalse(has_stock_history(product))
        response = self.client.patch(
            _detail_url(product.id), {"pack_size": "10", "pack_unit": "ML"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(Decimal(response.json()["pack_size"]), Decimal("10"))
        self.assertEqual(response.json()["pack_unit"], "ML")

    def test_put_with_unchanged_pack_fields_allowed_with_history(self):
        company = _company()
        product = _product(
            company=company, product_code="PACK-4", pack_size=Decimal("20"), pack_unit=PackUnit.LTR
        )
        # simulates stock history; the stock engine writes this field in production
        Product.objects.filter(pk=product.pk).update(qty_on_hand=Decimal("5"))
        product.refresh_from_db()
        response = self.client.put(
            _detail_url(product.id),
            {
                "product_code": "PACK-4",
                "company": company.id,
                "product_type": "Walmasta",
                "pack_size": "20",
                "pack_unit": "LTR",
                "selling_price": "100.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)


class TestProductDeactivateActivate(TestCase):
    """POST /{id}/deactivate/ and /activate/"""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        self.product = _product(product_code="DA-1", is_active=True)

    def test_deactivate(self):
        response = self.client.post(_deactivate_url(self.product.id))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.json()["is_active"])
        entry = AuditLog.objects.filter(action="product.deactivated").order_by("-id").first()
        self.assertEqual(entry.before_json["is_active"], True)
        self.assertEqual(entry.after_json["is_active"], False)

    def test_repeat_deactivate_writes_no_second_entry(self):
        self.client.post(_deactivate_url(self.product.id))
        before = AuditLog.objects.filter(action="product.deactivated").count()
        self.client.post(_deactivate_url(self.product.id))
        self.assertEqual(AuditLog.objects.filter(action="product.deactivated").count(), before)

    def test_activate(self):
        self.client.post(_deactivate_url(self.product.id))
        response = self.client.post(_activate_url(self.product.id))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.json()["is_active"])
        entry = AuditLog.objects.filter(action="product.activated").order_by("-id").first()
        self.assertEqual(entry.before_json["is_active"], False)
        self.assertEqual(entry.after_json["is_active"], True)

    def test_activate_already_active_writes_no_entry(self):
        before = AuditLog.objects.filter(action="product.activated").count()
        self.client.post(_activate_url(self.product.id))
        self.assertEqual(AuditLog.objects.filter(action="product.activated").count(), before)
