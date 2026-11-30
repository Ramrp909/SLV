from decimal import Decimal

import pytest
from common.errors import VALIDATION_ERROR
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from testsupport.legacy_catalog import (
    COMPANIES_URL,
    READINESS_URL,
    _auth_client,
    _gst_rate,
)

from apps.catalog.test_catalog_readiness_api import _company, _product

pytestmark = pytest.mark.api


class TestCompaniesList(TestCase):
    """GET /api/v1/catalog/companies/ - counts, filters, ordering, pagination."""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        self.alpha = _company(name="Alpha Paints", is_active=True, is_local=False)
        self.beta = _company(name="Beta Traders", is_active=False, is_local=True)
        self.gamma = _company(name="Gamma Co", is_active=True, is_local=False)
        self.delta = _company(name="Delta Local", is_active=True, is_local=True)
        _product(
            company=self.alpha,
            product_code="A-READY",
            product_type="Walmasta",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        _product(company=self.alpha, product_code="A-NOT", product_type="Blade")
        _product(
            company=self.alpha, product_code="A-INACT", product_type="Walmasta", is_active=False
        )
        _product(
            company=self.beta,
            product_code="B-1",
            product_type="Walmasta",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )

    def _counts(self, company):
        return {
            "product_count": company.product_count,
            "inactive_product_count": company.inactive_product_count,
            "billing_ready_count": company.billing_ready_count,
            "not_billing_ready_count": company.not_billing_ready_count,
        }

    def test_default_hides_inactive_companies(self):
        response = self.client.get(COMPANIES_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Alpha Paints", "Gamma Co", "Delta Local"})

    def test_include_inactive_shows_inactive_companies(self):
        response = self.client.get(COMPANIES_URL, {"include_inactive": "true"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Alpha Paints", "Beta Traders", "Gamma Co", "Delta Local"})

    def test_counts_for_mixed_products(self):
        response = self.client.get(COMPANIES_URL, {"include_inactive": "true"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = {item["name"]: item for item in response.json()["results"]}
        self.assertEqual(data["Alpha Paints"]["product_count"], 2)
        self.assertEqual(data["Alpha Paints"]["inactive_product_count"], 1)
        self.assertEqual(data["Alpha Paints"]["billing_ready_count"], 1)
        self.assertEqual(data["Alpha Paints"]["not_billing_ready_count"], 1)
        self.assertEqual(data["Beta Traders"]["product_count"], 1)
        self.assertEqual(data["Beta Traders"]["inactive_product_count"], 0)
        self.assertEqual(data["Beta Traders"]["billing_ready_count"], 1)
        self.assertEqual(data["Beta Traders"]["not_billing_ready_count"], 0)
        self.assertEqual(
            (
                data["Gamma Co"]["product_count"],
                data["Gamma Co"]["inactive_product_count"],
                data["Gamma Co"]["billing_ready_count"],
                data["Gamma Co"]["not_billing_ready_count"],
            ),
            (0, 0, 0, 0),
        )

    def test_company_with_no_products_shows_zeros(self):
        response = self.client.get(COMPANIES_URL)
        data = {item["name"]: item for item in response.json()["results"]}
        self.assertEqual(
            (
                data["Gamma Co"]["product_count"],
                data["Gamma Co"]["inactive_product_count"],
                data["Gamma Co"]["billing_ready_count"],
                data["Gamma Co"]["not_billing_ready_count"],
            ),
            (0, 0, 0, 0),
        )
        self.assertEqual(
            (
                data["Delta Local"]["product_count"],
                data["Delta Local"]["inactive_product_count"],
                data["Delta Local"]["billing_ready_count"],
                data["Delta Local"]["not_billing_ready_count"],
            ),
            (0, 0, 0, 0),
        )

    def test_inactive_products_do_not_count_in_product_count(self):
        response = self.client.get(COMPANIES_URL, {"include_inactive": "true"})
        data = {item["name"]: item for item in response.json()["results"]}
        self.assertEqual(data["Alpha Paints"]["product_count"], 2)

    def test_is_local_filter(self):
        response = self.client.get(COMPANIES_URL, {"is_local": "true", "include_inactive": "true"})
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Beta Traders", "Delta Local"})
        response = self.client.get(COMPANIES_URL, {"is_local": "false"})
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Alpha Paints", "Gamma Co"})

    def test_is_active_filter(self):
        response = self.client.get(
            COMPANIES_URL, {"is_active": "false", "include_inactive": "true"}
        )
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Beta Traders"})

    def test_search_case_insensitive_on_name(self):
        response = self.client.get(COMPANIES_URL, {"search": "alpha"})
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Alpha Paints"})
        response = self.client.get(COMPANIES_URL, {"search": "TRADERS", "include_inactive": "true"})
        names = {item["name"] for item in response.json()["results"]}
        self.assertEqual(names, {"Beta Traders"})
        response = self.client.get(COMPANIES_URL, {"search": "nonexistent"})
        self.assertEqual(response.json()["count"], 0)

    def test_ordering_by_name(self):
        response = self.client.get(COMPANIES_URL, {"include_inactive": "true", "ordering": "name"})
        names = [item["name"] for item in response.json()["results"]]
        self.assertEqual(names, ["Alpha Paints", "Beta Traders", "Delta Local", "Gamma Co"])
        response = self.client.get(COMPANIES_URL, {"include_inactive": "true", "ordering": "-name"})
        names = [item["name"] for item in response.json()["results"]]
        self.assertEqual(names, ["Gamma Co", "Delta Local", "Beta Traders", "Alpha Paints"])

    def test_ordering_by_product_count(self):
        response = self.client.get(
            COMPANIES_URL, {"include_inactive": "true", "ordering": "product_count"}
        )
        counts = [item["product_count"] for item in response.json()["results"]]
        self.assertEqual(counts, sorted(counts))
        response = self.client.get(
            COMPANIES_URL, {"include_inactive": "true", "ordering": "-product_count"}
        )
        counts = [item["product_count"] for item in response.json()["results"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_ordering_by_not_billing_ready_count(self):
        response = self.client.get(
            COMPANIES_URL, {"include_inactive": "true", "ordering": "not_billing_ready_count"}
        )
        counts = [item["not_billing_ready_count"] for item in response.json()["results"]]
        self.assertEqual(counts, sorted(counts))

    def test_ordering_invalid_field(self):
        response = self.client.get(COMPANIES_URL, {"ordering": "notafield"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], VALIDATION_ERROR)

    def test_invalid_boolean_params(self):
        for param in ("is_active", "is_local", "include_inactive"):
            with self.subTest(param=param):
                response = self.client.get(COMPANIES_URL, {param: "maybe"})
                self.assertEqual(
                    response.status_code, status.HTTP_400_BAD_REQUEST, response.content
                )
                self.assertEqual(response.json()["code"], VALIDATION_ERROR)

    def test_pagination(self):
        response = self.client.get(COMPANIES_URL, {"page_size": 2, "page": 1})
        data = response.json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(len(data["results"]), 2)
        self.assertIsNotNone(data["next"])
        response = self.client.get(COMPANIES_URL, {"page": 2, "page_size": 2})
        self.assertEqual(len(response.json()["results"]), 1)
        self.assertIsNone(response.json()["next"])

    def test_page_size_capped_at_100(self):
        for i in range(101):
            _company(name=f"Co {i:03d}")
        response = self.client.get(COMPANIES_URL, {"page_size": 200, "include_inactive": "true"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["count"], 105)
        self.assertEqual(len(response.json()["results"]), 100)

    def test_decimal_counts_are_integers(self):
        response = self.client.get(COMPANIES_URL)
        item = response.json()["results"][0]
        for field in (
            "product_count",
            "inactive_product_count",
            "billing_ready_count",
            "not_billing_ready_count",
        ):
            self.assertIsInstance(item[field], int)


class TestReadinessList(TestCase):
    """GET /api/v1/catalog/readiness/ - not billing ready products."""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        _gst_rate("5.00", "Low", False)
        self.c1 = _company(name="Alpha Paints")
        self.c2 = _company(name="Beta Traders")
        self.ready = _product(
            company=self.c1,
            product_code="R-1",
            product_type="Walmasta",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        self.m_price = _product(
            company=self.c1,
            product_code="M-PRICE",
            product_type="Walmasta",
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        self.m_rate = _product(
            company=self.c1,
            product_code="M-RATE",
            product_type="Blade",
            selling_price=Decimal("100"),
            hsn_code="3208",
        )
        self.m_rate_inactive = _product(
            company=self.c1,
            product_code="M-RATE-INACT",
            product_type="Blade",
            selling_price=Decimal("100"),
            gst_rate=Decimal("5.00"),
            hsn_code="3208",
        )
        self.m_hsn = _product(
            company=self.c1,
            product_code="M-HSN",
            product_type="Blade",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            category="Interiors",
        )
        self.m_all = _product(
            company=self.c2,
            product_code="M-ALL",
            product_type="Sandpaper",
        )
        self.wild_percent = _product(
            company=self.c2,
            product_code="W-PCT",
            product_type="100% Acrylic",
        )
        self.wild_underscore = _product(
            company=self.c2,
            product_code="W-UND",
            product_type="Plain",
            sub_type="A_B",
        )
        self.inactive = _product(
            company=self.c1,
            product_code="I-1",
            product_type="Walmasta",
            is_active=False,
        )

    def _codes(self, response):
        return {item["product_code"] for item in response.json()["results"]}

    def test_only_not_ready_active_products_by_default(self):
        response = self.client.get(READINESS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        codes = self._codes(response)
        self.assertEqual(
            codes,
            {"M-PRICE", "M-RATE", "M-RATE-INACT", "M-HSN", "M-ALL", "W-PCT", "W-UND"},
        )
        self.assertNotIn("R-1", codes)
        self.assertNotIn("I-1", codes)

    def test_include_inactive_adds_inactive_products(self):
        response = self.client.get(READINESS_URL, {"include_inactive": "true"})
        codes = self._codes(response)
        self.assertIn("I-1", codes)
        self.assertIn("M-ALL", codes)

    def test_missing_for_billing_lists(self):
        response = self.client.get(READINESS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = {item["product_code"]: item for item in response.json()["results"]}
        self.assertEqual(data["M-PRICE"]["missing_for_billing"], ["selling_price"])
        self.assertEqual(data["M-RATE"]["missing_for_billing"], ["gst_rate"])
        self.assertEqual(data["M-RATE-INACT"]["missing_for_billing"], ["gst_rate_inactive"])
        self.assertEqual(data["M-HSN"]["missing_for_billing"], ["hsn_code"])
        self.assertEqual(
            data["M-ALL"]["missing_for_billing"], ["selling_price", "gst_rate", "hsn_code"]
        )

    def test_items_have_expected_fields(self):
        response = self.client.get(READINESS_URL)
        item = {item["product_code"]: item for item in response.json()["results"]}["M-PRICE"]
        self.assertEqual(
            set(item),
            {
                "id",
                "product_code",
                "display_name",
                "company_name",
                "product_type",
                "sub_type",
                "sub_sub_type",
                "pack_size",
                "pack_unit",
                "missing_for_billing",
                "is_active",
            },
        )
        self.assertEqual(item["display_name"], "Alpha Paints Walmasta 1 PCS")
        self.assertEqual(item["company_name"], "Alpha Paints")
        self.assertEqual(item["product_type"], "Walmasta")
        self.assertIsInstance(item["pack_size"], str)

    def test_missing_filters(self):
        cases = {
            "selling_price": {"M-PRICE", "M-ALL", "W-PCT", "W-UND"},
            "gst_rate": {"M-RATE", "M-ALL", "W-PCT", "W-UND"},
            "gst_rate_inactive": {"M-RATE-INACT"},
            "hsn_code": {"M-HSN", "M-ALL", "W-PCT", "W-UND"},
        }
        for missing, expected in cases.items():
            with self.subTest(missing=missing):
                response = self.client.get(READINESS_URL, {"missing": missing})
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
                self.assertEqual(self._codes(response), expected)

    def test_invalid_missing_filter(self):
        response = self.client.get(READINESS_URL, {"missing": "notareason"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], VALIDATION_ERROR)

    def test_company_filter(self):
        response = self.client.get(READINESS_URL, {"company": self.c2.id})
        self.assertEqual(self._codes(response), {"M-ALL", "W-PCT", "W-UND"})
        response = self.client.get(READINESS_URL, {"company": self.c1.id})
        self.assertEqual(self._codes(response), {"M-PRICE", "M-RATE", "M-RATE-INACT", "M-HSN"})

    def test_company_filter_unknown_id_empty_page(self):
        response = self.client.get(READINESS_URL, {"company": 999999})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["count"], 0)
        self.assertEqual(response.json()["results"], [])

    def test_product_type_and_category_filters_are_case_insensitive_exact(self):
        response = self.client.get(READINESS_URL, {"product_type": "walmasta "})
        self.assertEqual(self._codes(response), {"M-PRICE"})
        response = self.client.get(READINESS_URL, {"product_type": "WALMASTA"})
        self.assertEqual(self._codes(response), {"M-PRICE"})
        response = self.client.get(READINESS_URL, {"category": "interiors"})
        self.assertEqual(self._codes(response), {"M-HSN"})
        response = self.client.get(READINESS_URL, {"category": "INTERIORS"})
        self.assertEqual(self._codes(response), {"M-HSN"})

    def test_search_multi_term_every_term_must_match(self):
        response = self.client.get(READINESS_URL, {"search": "sandpaper beta"})
        self.assertEqual(self._codes(response), {"M-ALL"})
        response = self.client.get(READINESS_URL, {"search": "sandpaper alpha"})
        self.assertEqual(self._codes(response), set())
        response = self.client.get(READINESS_URL, {"search": "zzz"})
        self.assertEqual(response.json()["count"], 0)

    def test_search_company_name_term(self):
        response = self.client.get(READINESS_URL, {"search": "traders"})
        self.assertEqual(self._codes(response), {"M-ALL", "W-PCT", "W-UND"})

    def test_search_wildcard_characters_match_literally(self):
        response = self.client.get(READINESS_URL, {"search": "%"})
        self.assertEqual(self._codes(response), {"W-PCT"})
        response = self.client.get(READINESS_URL, {"search": "_"})
        self.assertEqual(self._codes(response), {"W-UND"})
        response = self.client.get(READINESS_URL, {"search": "\\"})
        self.assertEqual(self._codes(response), set())

    def test_default_ordering_by_product_code(self):
        response = self.client.get(READINESS_URL)
        codes = [item["product_code"] for item in response.json()["results"]]
        self.assertEqual(codes, sorted(codes))

    def test_ordering_descending(self):
        response = self.client.get(READINESS_URL, {"ordering": "-product_code"})
        codes = [item["product_code"] for item in response.json()["results"]]
        self.assertEqual(codes, sorted(codes, reverse=True))

    def test_ordering_invalid_field(self):
        response = self.client.get(READINESS_URL, {"ordering": "notafield"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], VALIDATION_ERROR)

    def test_pagination(self):
        response = self.client.get(READINESS_URL, {"page_size": 2, "page": 1})
        data = response.json()
        self.assertEqual(data["count"], 7)
        self.assertEqual(len(data["results"]), 2)
        response = self.client.get(READINESS_URL, {"page": 3, "page_size": 2})
        self.assertEqual(len(response.json()["results"]), 2)

    def test_fully_ready_product_never_appears(self):
        response = self.client.get(READINESS_URL, {"include_inactive": "true"})
        self.assertNotIn("R-1", self._codes(response))

    def test_constant_query_count_independent_of_page_size(self):
        for i in range(50):
            _product(company=self.c1, product_code=f"QC-{i:02d}", product_type="T")
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(READINESS_URL, {"page_size": 1})
        count_one = len(ctx.captured_queries)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(READINESS_URL, {"page_size": 50})
        count_fifty = len(ctx.captured_queries)
        self.assertEqual(count_one, count_fifty, f"{count_one} != {count_fifty}")
