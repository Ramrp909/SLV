from decimal import Decimal

import pytest
from common.errors import METHOD_NOT_ALLOWED
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_catalog import (
    COMPANIES_URL,
    COMPANY_LIST_URL,
    PRODUCT_LIST_URL,
    READINESS_SUMMARY_URL,
    READINESS_URL,
    _auth_client,
    _gst_rate,
)

from apps.catalog.models import Company, PackUnit, Product
from apps.catalog.selectors import missing_for_billing


def _company(name="Berger", is_active=True, is_local=False):
    company = Company.objects.filter(name__iexact=name).first()

    if company is None:
        company = Company.objects.create(name=name, is_active=is_active, is_local=is_local)

    return company


def _product(
    company=None,
    product_code="X-1",
    product_type="T",
    pack_size=Decimal("1"),
    pack_unit=PackUnit.PCS,
    is_active=True,
    selling_price=None,
    gst_rate=None,
    hsn_code=None,
    category=None,
    sub_type=None,
    sub_sub_type=None,
):
    if company is None:
        company = _company()

    instance = Product(
        product_code=product_code,
        company=company,
        product_type=product_type,
        pack_size=pack_size,
        pack_unit=pack_unit,
        is_active=is_active,
        selling_price=selling_price,
        gst_rate=gst_rate,
        hsn_code=hsn_code,
        category=category,
        sub_type=sub_type,
        sub_sub_type=sub_sub_type,
    )

    instance.save()

    return instance


pytestmark = pytest.mark.api


class TestCatalogAuthentication(TestCase):
    """401 without a token for every endpoint and verb."""

    def setUp(self):
        self.client = APIClient()

    def test_endpoints_require_authentication(self):
        cases = [
            ("GET", COMPANIES_URL),
            ("POST", COMPANIES_URL),
            ("PUT", COMPANIES_URL),
            ("PATCH", COMPANIES_URL),
            ("DELETE", COMPANIES_URL),
            ("GET", READINESS_URL),
            ("POST", READINESS_URL),
            ("PUT", READINESS_URL),
            ("PATCH", READINESS_URL),
            ("DELETE", READINESS_URL),
            ("GET", READINESS_SUMMARY_URL),
            ("POST", READINESS_SUMMARY_URL),
            ("PUT", READINESS_SUMMARY_URL),
            ("PATCH", READINESS_SUMMARY_URL),
            ("DELETE", READINESS_SUMMARY_URL),
        ]
        for method, url in cases:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method.lower())(url)
                self.assertEqual(
                    response.status_code,
                    status.HTTP_401_UNAUTHORIZED,
                    f"{method} {url} returned {response.status_code}: {response.content}",
                )


class TestCatalogMethodNotAllowed(TestCase):
    """POST, PUT, PATCH and DELETE return 405 in the standard format."""

    def setUp(self):
        self.client = _auth_client()

    def test_write_methods_return_405(self):
        for url in (COMPANIES_URL, READINESS_URL, READINESS_SUMMARY_URL):
            for method in ("post", "put", "patch", "delete"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url, {}, format="json")
                    self.assertEqual(
                        response.status_code,
                        status.HTTP_405_METHOD_NOT_ALLOWED,
                        f"{method.upper()} {url} returned {response.status_code}: {response.content}",
                    )
                    data = response.json()
                    self.assertEqual(data["code"], METHOD_NOT_ALLOWED)
                    self.assertEqual(data["fields"], {})


class TestCatalogRoutes(TestCase):
    """Existing routes unchanged; new routes mounted with trailing slash."""

    def test_product_and_company_route_names_unchanged(self):
        self.assertEqual(reverse("catalog:product-list"), PRODUCT_LIST_URL)
        self.assertEqual(reverse("catalog:company-list"), COMPANY_LIST_URL)

    def test_new_routes_resolve(self):
        resolve(COMPANIES_URL)
        resolve(READINESS_URL)
        resolve(READINESS_SUMMARY_URL)

    def test_missing_trailing_slash_returns_404(self):
        for url in (COMPANIES_URL, READINESS_URL, READINESS_SUMMARY_URL):
            with self.subTest(url=url):
                response = self.client.get(url.rstrip("/"))
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)


class TestReadinessEquivalence(TestCase):
    """missing_for_billing agrees with the model across every condition combination."""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        _gst_rate("5.00", "Low", False)
        self.company = _company(name="Equivalence Co")

    def test_all_combinations_agree(self):
        price_cases = (("set", Decimal("100")), ("none", None))
        rate_cases = (
            ("approved", Decimal("18.00")),
            ("none", None),
            ("deactivated", Decimal("5.00")),
        )
        hsn_cases = (("set", "3208"), ("empty", ""))
        expected = {
            ("none", "none", "empty"): ["selling_price", "gst_rate", "hsn_code"],
            ("none", "none", "set"): ["selling_price", "gst_rate"],
            ("none", "approved", "empty"): ["selling_price", "hsn_code"],
            ("none", "approved", "set"): ["selling_price"],
            ("none", "deactivated", "empty"): ["selling_price", "gst_rate_inactive", "hsn_code"],
            ("none", "deactivated", "set"): ["selling_price", "gst_rate_inactive"],
            ("set", "none", "empty"): ["gst_rate", "hsn_code"],
            ("set", "none", "set"): ["gst_rate"],
            ("set", "approved", "empty"): ["hsn_code"],
            ("set", "approved", "set"): [],
            ("set", "deactivated", "empty"): ["gst_rate_inactive", "hsn_code"],
            ("set", "deactivated", "set"): ["gst_rate_inactive"],
        }
        wanted_by_code = {}
        products = []
        for (p_label, price), (r_label, rate), (h_label, hsn) in (
            (p, r, h) for p in price_cases for r in rate_cases for h in hsn_cases
        ):
            code = f"EQ-{p_label}-{r_label}-{h_label}"
            product = _product(
                company=self.company,
                product_code=code,
                product_type="T",
                selling_price=price,
                gst_rate=rate,
                hsn_code=hsn,
            )
            wanted_by_code[product.product_code] = expected[(p_label, r_label, h_label)]
            products.append(product)

        ready_pks = set(Product.objects.billing_ready().values_list("pk", flat=True))
        not_ready_pks = set(Product.objects.not_billing_ready().values_list("pk", flat=True))
        for product in products:
            code = product.product_code
            wanted = wanted_by_code[code]
            self.assertEqual(missing_for_billing(product), wanted, code)
            self.assertEqual(product.billing_ready, wanted == [], code)
            self.assertEqual(product.pk in ready_pks, wanted == [], code)
            self.assertEqual(product.pk in not_ready_pks, wanted != [], code)

    def test_endpoint_membership_matches_missing_for_billing(self):
        _product(
            company=self.company,
            product_code="EQ-READY",
            product_type="T",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        _product(company=self.company, product_code="EQ-NOT", product_type="T")
        response = self.client.get(READINESS_URL)
        codes = {item["product_code"] for item in response.json()["results"]}
        self.assertEqual(codes, {"EQ-NOT"})
        response = self.client.get(READINESS_URL, {"include_inactive": "true"})
        self.assertEqual({item["product_code"] for item in response.json()["results"]}, {"EQ-NOT"})


class TestReadinessSummary(TestCase):
    """GET /api/v1/catalog/readiness/summary/"""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        _gst_rate("5.00", "Low", False)
        self.company = _company(name="Summary Co")
        _product(
            company=self.company,
            product_code="S-READY",
            product_type="Walmasta",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        _product(
            company=self.company,
            product_code="S-PRICE",
            product_type="Walmasta",
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        _product(
            company=self.company,
            product_code="S-RATE",
            product_type="Blade",
            selling_price=Decimal("100"),
            hsn_code="3208",
        )
        _product(
            company=self.company,
            product_code="S-HSN",
            product_type="Blade",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
        )
        _product(
            company=self.company,
            product_code="S-PRICE-HSN",
            product_type="Blade",
            gst_rate=Decimal("18.00"),
        )
        _product(
            company=self.company,
            product_code="S-RATEINACT-HSN",
            product_type="Sandpaper",
            selling_price=Decimal("100"),
            gst_rate=Decimal("5.00"),
        )
        _product(company=self.company, product_code="S-ALL", product_type="Putty")
        _product(
            company=self.company, product_code="S-INACTIVE", product_type="Putty", is_active=False
        )

    def test_summary_counts_with_overlap(self):
        response = self.client.get(READINESS_SUMMARY_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual(data["active_products"], 7)
        self.assertEqual(data["billing_ready"], 1)
        self.assertEqual(data["not_billing_ready"], 6)
        self.assertEqual(data["billing_ready"] + data["not_billing_ready"], data["active_products"])
        missing = data["missing"]
        self.assertEqual(missing["selling_price"], 3)
        self.assertEqual(missing["gst_rate"], 2)
        self.assertEqual(missing["gst_rate_inactive"], 1)
        self.assertEqual(missing["hsn_code"], 4)
        self.assertEqual(sum(missing.values()), 10)  # reasons overlap: more than not_billing_ready

    def test_inactive_products_excluded_from_summary(self):
        response = self.client.get(READINESS_SUMMARY_URL)
        self.assertEqual(response.json()["active_products"], 7)


class TestCatalogQueryCounts(TestCase):
    """Each endpoint runs a constant number of queries for 1 and 50 rows."""

    def setUp(self):
        self.client = _auth_client()
        _gst_rate("18.00", "Standard", True)
        self.company = _company(name="Query Co")

    def _query_count(self, url, params=None):
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(url, params or {})
        return len(ctx.captured_queries)

    def test_companies_constant_queries(self):
        for i in range(50):
            _product(company=self.company, product_code=f"CQ-{i:02d}")
        one = self._query_count(COMPANIES_URL, {"page_size": 1})
        fifty = self._query_count(COMPANIES_URL, {"page_size": 50, "include_inactive": "true"})
        self.assertEqual(one, fifty)

    def test_readiness_constant_queries(self):
        for i in range(50):
            _product(company=self.company, product_code=f"RQ-{i:02d}")
        one = self._query_count(READINESS_URL, {"page_size": 1})
        fifty = self._query_count(READINESS_URL, {"page_size": 50})
        self.assertEqual(one, fifty)

    def test_summary_constant_queries(self):
        one = self._query_count(READINESS_SUMMARY_URL)
        fifty = self._query_count(READINESS_SUMMARY_URL)
        self.assertEqual(one, fifty)
