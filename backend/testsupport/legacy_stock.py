"""Test-support helpers shared by re-organised apps/stock test files.
Moved byte-identical from legacy apps/stock/test_stock_service.py.
testsupport must never be imported by production code (apps/, config/, common/).
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model

from apps.catalog.models import Company, PackUnit, Product
from apps.core.models import AppSettings
from apps.stock.models import MovementType
from apps.stock.services import MovementRequest

User = get_user_model()

OPENING = MovementType.OPENING

SALE = MovementType.SALE

ADJ_OUT = MovementType.ADJ_OUT

PURCHASE = MovementType.PURCHASE

SALE_RETURN = MovementType.SALE_RETURN

CANCEL_REVERSAL = MovementType.CANCEL_REVERSAL

PURCHASE_RETURN = MovementType.PURCHASE_RETURN

ADJ_IN = MovementType.ADJ_IN

TODAY = date(2026, 11, 5)


def _company(name="Berger Paints"):
    company = Company.objects.filter(name__iexact=name).first()
    if company is None:
        company = Company.objects.create(name=name)
    return company


def _product(
    company=None, product_code="STK-1", track_stock=True, allow_fractional_qty=False, **kwargs
):
    if company is None:
        company = _company()
    defaults = {
        "product_code": product_code,
        "company": company,
        "product_type": "Walmasta",
        "pack_size": Decimal("20"),
        "pack_unit": PackUnit.LTR,
        "track_stock": track_stock,
        "allow_fractional_qty": allow_fractional_qty,
    }
    defaults.update(kwargs)
    return Product.objects.create(**defaults)


def _settings(allow_negative_stock=False):
    settings = AppSettings.get_settings()
    settings.allow_negative_stock = allow_negative_stock
    settings.save()
    return settings


def _movement(
    product_id,
    movement_type=SALE,
    quantity=Decimal("1"),
    movement_date=TODAY,
    unit_cost=None,
    reference_type="",
    reference_id="",
    reason="",
):
    return MovementRequest(
        product_id=product_id,
        movement_type=movement_type,
        quantity=quantity,
        movement_date=movement_date,
        unit_cost=unit_cost,
        reference_type=reference_type,
        reference_id=reference_id,
        reason=reason,
    )
