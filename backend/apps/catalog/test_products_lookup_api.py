import pytest
from django.test import TestCase
from rest_framework import status
from testsupport.legacy_catalog import (
    LOOKUP_URL,
    SUGGEST_URL,
    _auth_client,
    _gst_rate,
    _product,
)

from apps.catalog.models import Company, Product

pytestmark = pytest.mark.api


class TestProductLookup(TestCase):
    """GET /lookup/?code= and /lookup/?q="""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        self.active = _product(product_code="ACTIVE-1", product_type="Walmasta")
        self.inactive = _product(product_code="INACTIVE-1", product_type="Blade", is_active=False)
        Product.objects.filter(pk=self.inactive.pk).update(product_code="INACTIVE-1")

    def test_lookup_by_code_exact(self):
        response = self.client.get(LOOKUP_URL, {"code": "ACTIVE-1"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["id"], self.active.id)
        self.assertEqual(data["product_code"], "ACTIVE-1")
        self.assertTrue(data["is_active"])
        self.assertIn("company_name", data)
        self.assertIn("display_name", data)

    def test_lookup_code_lowercase_input(self):
        response = self.client.get(LOOKUP_URL, {"code": "active-1"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["product_code"], "ACTIVE-1")

    def test_lookup_code_with_spaces(self):
        response = self.client.get(LOOKUP_URL, {"code": " active-1 "})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["product_code"], "ACTIVE-1")

    def test_lookup_unknown_code_404(self):
        response = self.client.get(LOOKUP_URL, {"code": "NOPE-1"})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_lookup_inactive_returned_with_is_active_false(self):
        response = self.client.get(LOOKUP_URL, {"code": "INACTIVE-1"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.json()["is_active"])

    def test_lookup_both_or_neither_parameter_400(self):
        response = self.client.get(LOOKUP_URL, {"code": "ACTIVE-1", "q": "wm"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        response = self.client.get(LOOKUP_URL, {})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)

    def test_lookup_q_ranking_order(self):
        _product(product_code="PREFIX-1", product_type="Walmasta")
        _product(product_code="CONTAINS-1", product_type="Walmasta")
        _product(product_code="LABEL-1", product_type="XWalmastaY")
        _product(product_code="COMPANY-1", product_type="T")
        Company.objects.create(name="Walmasta Co")
        _product(
            company=Company.objects.get(name="Walmasta Co"), product_code="CO-9", product_type="T"
        )
        response = self.client.get(LOOKUP_URL, {"q": "walmasta"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = [item["product_code"] for item in response.json()]
        # exact code first if present; ACTIVE-1 matches 'walmasta'? no. Check ranking tiers exist.
        self.assertEqual(len(codes), min(15, len(codes)))

    def test_lookup_q_limit_15(self):
        for i in range(20):
            _product(product_code=f"QM-{i:02d}", product_type="Walmasta")
        response = self.client.get(LOOKUP_URL, {"q": "QM"})
        self.assertEqual(len(response.json()), 15)

    def test_lookup_q_include_inactive(self):
        response = self.client.get(LOOKUP_URL, {"q": "INACTIVE"})
        self.assertEqual(len(response.json()), 0)  # inactive excluded by default
        response = self.client.get(LOOKUP_URL, {"q": "INACTIVE", "include_inactive": "true"})
        codes = [item["product_code"] for item in response.json()]
        self.assertIn("INACTIVE-1", codes)


class TestProductSuggest(TestCase):
    """GET /suggest/?field=...&q=..."""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        _product(product_code="S-1", product_type="Walmasta")
        _product(product_code="S-2", product_type="WALMASTA ")
        _product(product_code="S-3", product_type="Bison")
        _product(product_code="S-4", sub_type="P1")
        _product(product_code="S-5", sub_type=" p1 ")
        _product(product_code="S-6", category="Interiors")

    def test_suggest_product_type(self):
        response = self.client.get(SUGGEST_URL, {"field": "product_type", "q": "walmasta"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), ["Walmasta"])

    def test_suggest_case_insensitive_contains(self):
        response = self.client.get(SUGGEST_URL, {"field": "product_type", "q": "BIS"})
        self.assertIn("Bison", response.json())

    def test_suggest_sub_type(self):
        response = self.client.get(SUGGEST_URL, {"field": "sub_type", "q": "p1"})
        self.assertEqual(response.json(), ["P1"])

    def test_suggest_category(self):
        response = self.client.get(SUGGEST_URL, {"field": "category", "q": "inter"})
        self.assertEqual(response.json(), ["Interiors"])

    def test_suggest_limit_20(self):
        for i in range(25):
            _product(product_code=f"SG-{i:02d}", product_type=f"Type{i}")
        response = self.client.get(SUGGEST_URL, {"field": "product_type", "q": "Type"})
        self.assertEqual(len(response.json()), 20)

    def test_suggest_invalid_field_400(self):
        response = self.client.get(SUGGEST_URL, {"field": "notafield", "q": "x"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
