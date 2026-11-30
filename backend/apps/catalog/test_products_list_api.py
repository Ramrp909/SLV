from decimal import Decimal

import pytest
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from testsupport.legacy_catalog import (
    LIST_URL,
    _auth_client,
    _company,
    _product,
    _ProductListMixin,
)

from apps.catalog.models import PackUnit, Product

pytestmark = pytest.mark.api


class TestProductList(TestCase, _ProductListMixin):
    """GET /api/v1/products/ - filters, search, ordering, pagination."""

    def setUp(self):
        self.client = _auth_client()
        self._make_products()

    def test_list_default_ordering_by_product_code(self):
        response = self.client.get(LIST_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = [item["product_code"] for item in response.json()["results"]]
        self.assertEqual(codes, sorted(codes))

    def test_company_filter(self):
        response = self.client.get(LIST_URL, {"company": self.p1.company_id})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-1", "A-2"})

    def test_category_product_type_pack_unit_filters_are_case_insensitive_exact(self):
        response = self.client.get(LIST_URL, {"product_type": "walmasta "})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-1", "B-1"})
        response = self.client.get(LIST_URL, {"pack_unit": "ltr"})
        self.assertEqual({item["product_code"] for item in response.json()["results"]}, {"A-1"})

    def test_is_active_filter(self):
        response = self.client.get(LIST_URL, {"is_active": "true"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-1", "A-2"})
        response = self.client.get(LIST_URL, {"is_active": "false"})
        self.assertEqual({item["product_code"] for item in response.json()["results"]}, {"B-1"})

    def test_track_stock_filter(self):
        response = self.client.get(LIST_URL, {"track_stock": "false"})
        self.assertEqual({item["product_code"] for item in response.json()["results"]}, {"B-1"})

    def test_billing_ready_true_filter(self):
        response = self.client.get(LIST_URL, {"billing_ready": "true"})
        self.assertEqual(
            {item["product_code"] for item in response.json()["results"]}, {"A-1", "B-1"}
        )

    def test_billing_ready_false_filter(self):
        response = self.client.get(LIST_URL, {"billing_ready": "false"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-2"})

    def test_stock_status_in(self):
        response = self.client.get(LIST_URL, {"stock_status": "in"})
        self.assertEqual({item["product_code"] for item in response.json()["results"]}, {"A-1"})

    def test_stock_status_low_qty_equals_min_stock(self):
        # p1: qty 10, min_stock 5 -> not low (qty > min_stock). Make p_low with qty == min_stock.
        company = _company(name="LowCo")
        _product(
            company=company,
            product_code="LOW-1",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
            track_stock=True,
            qty_on_hand=Decimal("5"),
            min_stock=Decimal("5"),
            selling_price=Decimal("10"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        Product.objects.filter(product_code="LOW-1").update(qty_on_hand=Decimal("5"))
        response = self.client.get(LIST_URL, {"stock_status": "low"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertIn("LOW-1", codes)
        self.assertNotIn("A-1", codes)  # qty 10 > min 5

    def test_stock_status_out_qty_zero(self):
        # p2 qty 0 track_stock True -> out
        response = self.client.get(LIST_URL, {"stock_status": "out"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertIn("A-2", codes)

    def test_stock_status_track_stock_false_never_low_or_out(self):
        response = self.client.get(LIST_URL, {"stock_status": "low"})
        self.assertNotIn("B-1", {item["product_code"] for item in response.json()["results"]})
        response = self.client.get(LIST_URL, {"stock_status": "out"})
        self.assertNotIn("B-1", {item["product_code"] for item in response.json()["results"]})

    def test_search_single_term(self):
        response = self.client.get(LIST_URL, {"search": "wal"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-1", "B-1"})

    def test_search_multiple_terms_every_term_must_match(self):
        response = self.client.get(LIST_URL, {"search": "walmasta alpha"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"A-1"})
        # "zzz" matches nothing
        response = self.client.get(LIST_URL, {"search": "zzz"})
        self.assertEqual(response.json()["count"], 0)

    def test_search_company_name_term(self):
        response = self.client.get(LIST_URL, {"search": "beta"})
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"B-1"})

    def test_ordering_ascending_and_descending(self):
        for field in ("product_code", "product_type", "created_at", "qty_on_hand", "selling_price"):
            with self.subTest(field=field):
                response = self.client.get(LIST_URL, {"ordering": field})
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
                response = self.client.get(LIST_URL, {"ordering": f"-{field}"})
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_ordering_invalid_field(self):
        response = self.client.get(LIST_URL, {"ordering": "notafield"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)

    def test_pagination(self):
        response = self.client.get(LIST_URL, {"page_size": 2, "page": 1})
        data = response.json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(len(data["results"]), 2)
        self.assertIsNotNone(data["next"])
        response = self.client.get(LIST_URL, {"page": 2, "page_size": 2})
        self.assertEqual(len(response.json()["results"]), 1)
        self.assertIsNone(response.json()["next"])

    def test_list_constant_query_count_independent_of_page_size(self):
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(LIST_URL, {"page_size": 1})
        count_one = len(ctx.captured_queries)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(LIST_URL, {"page_size": 50})
        count_fifty = len(ctx.captured_queries)
        self.assertEqual(count_one, count_fifty, f"{count_one} != {count_fifty}")
