import pytest
from django.test import TestCase
from rest_framework import status
from testsupport.legacy_catalog import (
    LIST_URL,
    LOOKUP_URL,
    _auth_client,
    _company,
    _gst_rate,
    _product,
)

pytestmark = pytest.mark.api


class TestProductSearchWildcards(TestCase):
    """Search must treat %, _, \\ as literals, not SQL wildcards.

    Django's icontains already escapes LIKE wildcards on PostgreSQL, so these
    tests serve as regression tests. The search code uses icontains for that
    reason.
    """

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        # No company name contains %, _, or \ so company__name never matches
        # wildcard-alone searches.
        self.c1 = _company(name="Alpha Paints")
        self.c2 = _company(name="Beta Paints")
        self.p1 = _product(company=self.c1, product_code="PCT-1", product_type="100% Acrylic")
        self.p2 = _product(company=self.c1, product_code="PCT-2", product_type="100 Acrylic")
        self.p3 = _product(company=self.c2, product_code="ST-1", sub_type="A_B")
        self.p4 = _product(company=self.c2, product_code="ST-2", sub_type="AXB")
        self.p5 = _product(company=self.c2, product_code="BS-1", product_type="Pack\\Set")

    def test_search_percent_literal(self):
        response = self.client.get(LIST_URL, {"search": "100%"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"PCT-1"})

    def test_search_underscore_literal(self):
        response = self.client.get(LIST_URL, {"search": "a_b"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"ST-1"})

    def test_search_percent_alone(self):
        response = self.client.get(LIST_URL, {"search": "%"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"PCT-1"})

    def test_search_underscore_alone(self):
        response = self.client.get(LIST_URL, {"search": "_"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"ST-1"})

    def test_search_backslash(self):
        response = self.client.get(LIST_URL, {"search": "\\"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"BS-1"})

    def test_search_long_text(self):
        response = self.client.get(LIST_URL, {"search": "A" * 500})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["count"], 0)

    def test_search_spaces_only(self):
        response = self.client.get(LIST_URL, {"search": "   "})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_search_sql_injection(self):
        response = self.client.get(LIST_URL, {"search": "'; DROP TABLE products;"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["count"], 0)

    def test_lookup_q_percent(self):
        response = self.client.get(LOOKUP_URL, {"q": "100%"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()}
        self.assertEqual(codes, {"PCT-1"})

    def test_lookup_q_underscore(self):
        response = self.client.get(LOOKUP_URL, {"q": "a_b"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()}
        self.assertEqual(codes, {"ST-1"})

    def test_filter_product_type_percent(self):
        response = self.client.get(LIST_URL, {"product_type": "100% Acrylic"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"PCT-1"})

    def test_filter_sub_type_underscore(self):
        response = self.client.get(LIST_URL, {"sub_type": "A_B"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"ST-1"})

    def test_search_company_underscore(self):
        c3 = _company(name="Ab_Paints")
        _product(company=c3, product_code="AP-1", product_type="Test")
        response = self.client.get(LIST_URL, {"search": "ab_paints"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"AP-1"})
