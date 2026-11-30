"""Test-support helpers shared by re-organised apps/catalog test files.
Moved byte-identical from legacy apps/catalog/test_products_api.py and apps/catalog/test_products_db.py.
testsupport must never be imported by production code (apps/, config/, common/).
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.catalog.models import Company, PackUnit, Product
from apps.core.models import GstRate

User = get_user_model()

LIST_URL = "/api/v1/products/"

LOOKUP_URL = "/api/v1/products/lookup/"

SUGGEST_URL = "/api/v1/products/suggest/"


def _auth_client():
    client = APIClient()
    user = User.objects.create_user(username="owner", password="SecurePass123!")
    client.force_authenticate(user)
    return client


def _company(name="Berger"):
    company = Company.objects.filter(name__iexact=name).first()
    if company is None:
        company = Company.objects.create(name=name)
    return company


def _gst_rate(rate="18.00", label="Standard", is_active=True):
    rate = Decimal(rate)
    obj = GstRate.objects.filter(rate=rate).first()
    if obj is None:
        obj = GstRate.objects.create(rate=rate, label=label, is_active=is_active)
    return obj


def _product(company=None, commit=True, **kwargs):
    if company is None:
        company = _company()
    defaults = {
        "product_code": "BGR-WM-P1-20L",
        "company": company,
        "product_type": "Walmasta",
        "pack_size": Decimal("20"),
        "pack_unit": PackUnit.LTR,
    }
    defaults.update(kwargs)
    instance = Product(**defaults)
    if commit:
        instance.save()
    return instance


def _detail_url(pk):
    return f"/api/v1/products/{pk}/"


def _deactivate_url(pk):
    return f"/api/v1/products/{pk}/deactivate/"


def _activate_url(pk):
    return f"/api/v1/products/{pk}/activate/"


class _ProductListMixin:
    def _make_products(self):
        c1 = _company(name="Alpha")
        c2 = _company(name="Beta")
        _gst_rate("18.00", "Standard", True)
        self.p1 = _product(
            company=c1,
            product_code="A-1",
            product_type="Walmasta",
            pack_unit=PackUnit.LTR,
            is_active=True,
            track_stock=True,
            qty_on_hand=Decimal("10"),
            min_stock=Decimal("5"),
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        self.p2 = _product(
            company=c1,
            product_code="A-2",
            product_type="Blade",
            pack_unit=PackUnit.PCS,
            is_active=True,
            track_stock=True,
            qty_on_hand=Decimal("0"),
            min_stock=Decimal("5"),
            selling_price=None,
            gst_rate=None,
            hsn_code="",
        )
        self.p3 = _product(
            company=c2,
            product_code="B-1",
            product_type="Walmasta",
            pack_unit=PackUnit.KG,
            is_active=False,
            track_stock=False,
            qty_on_hand=Decimal("0"),
            min_stock=None,
            selling_price=Decimal("50"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        # p3 qty 0 but track_stock False -> never out/low
        Product.objects.filter(pk=self.p3.pk).update(qty_on_hand=Decimal("0"))


class _EmptyQuerySet:
    """QuerySet-like that reports no matches (forces the DB constraint to fire)."""

    def __init__(self, *args, **kwargs):
        pass

    def exclude(self, *args, **kwargs):
        return self

    def exists(self):
        return False

    def first(self):
        return None

    def __iter__(self):
        return iter([])

    def count(self):
        return 0


class _ProductMixin:
    """Helper to build a minimally valid product."""

    def _company(self, name="Berger"):
        company = Company.objects.filter(name__iexact=name).first()
        if company is None:
            company = Company.objects.create(name=name)
        return company

    def _product(self, company=None, commit=True, **kwargs):
        if company is None:
            company = self._company()
        defaults = {
            "product_code": "BGR-WM-P1-20L",
            "company": company,
            "product_type": "Walmasta",
            "pack_size": Decimal("20"),
            "pack_unit": PackUnit.LTR,
        }
        defaults.update(kwargs)
        instance = Product(**defaults)
        if commit:
            instance.save()
        return instance


COMPANIES_URL = "/api/v1/catalog/companies/"

READINESS_URL = "/api/v1/catalog/readiness/"

READINESS_SUMMARY_URL = "/api/v1/catalog/readiness/summary/"

PRODUCT_LIST_URL = "/api/v1/products/"

COMPANY_LIST_URL = "/api/v1/companies/"
