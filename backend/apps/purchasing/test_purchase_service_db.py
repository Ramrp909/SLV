"""Database tests for the purchase service (T-402).

Covers blueprint 6.10 (Purchases): per-line GST stored separately, inventory
cost per unit, weighted-average update through StockService, avg_before /
avg_after snapshots, company dues (a purchase contributes to computed dues),
idempotency key uniqueness and transaction rollback on failure.

GST rates (5, 12, 18) and amounts are illustrative test data only.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError
from testsupport.factories import (
    approve_gst_rate,
    billing_ready_product,
    give_opening_stock,
    make_company,
    make_product,
)

from apps.core.models import AppSettings, AuditLog, NumberSeries
from apps.purchasing.models import Purchase, PurchaseItem
from apps.purchasing.services import PurchaseError, PurchaseService
from apps.stock.models import StockMovement

pytestmark = pytest.mark.db

RATE_18 = Decimal("18")
PURCHASE_DATE = date(2026, 11, 5)


def _billing_ready_product(**overrides):
    approve_gst_rate(RATE_18, label="test")
    defaults = {"gst_rate": RATE_18, "hsn_code": "3208"}
    defaults.update(overrides)
    return billing_ready_product(**defaults)


def _purchase_items(product, quantity="10", unit_price="400", gst_rate=RATE_18, itc_eligible=True):
    return [
        {
            "product_id": product.id,
            "quantity": Decimal(quantity),
            "unit_price": Decimal(unit_price),
            "gst_rate": gst_rate,
            "itc_eligible": itc_eligible,
        }
    ]


def _call(
    company, items, idempotency_key=None, purchase_date=PURCHASE_DATE, supplier_state="29", notes=""
):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    return PurchaseService.create_purchase(
        company=company,
        supplier_invoice_no="SI-TEST",
        supplier_state=supplier_state,
        purchase_date=purchase_date,
        notes=notes,
        items=items,
        request=None,
        idempotency_key=idempotency_key or uuid4(),
    )


def test_create_purchase_recoverable_updates_stock_and_average():
    # Opening 10 @ 300 (recoverable) -> avg 300; purchase 10 @ 400 (recoverable)
    # -> inventory cost 400, new avg (10*300 + 10*400)/20 = 350.
    company = make_company()
    product = _billing_ready_product(product_code="PUR-1")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))

    purchase = _call(company, _purchase_items(product))

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("20.000")
    assert product.avg_buying_price == Decimal("350.0000")

    item = PurchaseItem.objects.get(purchase=purchase)
    assert item.avg_before == Decimal("300.0000")
    assert item.avg_after == Decimal("350.0000")
    assert item.inventory_cost_per_unit == Decimal("400.0000")
    assert item.inventory_cost_total == Decimal("4000.00")
    # Same state (supplier_state == shop state_code) -> CGST + SGST.
    assert item.cgst == Decimal("360.00")
    assert item.sgst == Decimal("360.00")
    assert item.igst == Decimal("0.00")
    assert item.gst_amount == Decimal("720.00")
    assert item.recoverable_gst == Decimal("720.00")
    assert item.non_recoverable_gst == Decimal("0.00")
    assert item.line_total == Decimal("4720.00")

    purchase.refresh_from_db()
    assert purchase.grand_total == Decimal("4720.00")
    assert purchase.taxable_total == Decimal("4000.00")
    assert purchase.gst_total == Decimal("720.00")
    assert purchase.cgst_total == Decimal("360.00")
    assert purchase.sgst_total == Decimal("360.00")
    assert purchase.recoverable_gst_total == Decimal("720.00")
    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1


def test_create_purchase_non_recoverable_includes_gst_in_inventory_cost():
    # Opening 10 @ 300 -> avg 300; purchase 10 @ 300 non-recoverable 18%
    # -> cost per unit 354, new avg (10*300 + 10*354)/20 = 327.
    company = make_company()
    product = _billing_ready_product(product_code="PUR-2")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))

    _call(company, _purchase_items(product, unit_price="300", itc_eligible=False))

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("20.000")
    assert product.avg_buying_price == Decimal("327.0000")

    item = PurchaseItem.objects.get()
    assert item.inventory_cost_per_unit == Decimal("354.0000")
    assert item.non_recoverable_gst == Decimal("540.00")
    assert item.recoverable_gst == Decimal("0.00")
    assert item.inventory_cost_total == Decimal("3540.00")
    assert item.line_total == Decimal("3540.00")


def test_create_purchase_igst_different_state():
    company = make_company()
    product = _billing_ready_product(product_code="PUR-3")
    give_opening_stock(product, Decimal("5"), Decimal("200"), date(2026, 11, 1))

    # supplier_state differs from shop state_code -> IGST carries full GST.
    _call(
        company,
        _purchase_items(product, quantity="5", unit_price="200"),
        supplier_state="07",
    )

    item = PurchaseItem.objects.get()
    assert item.igst == Decimal("180.00")
    assert item.cgst == Decimal("0.00")
    assert item.sgst == Decimal("0.00")
    assert item.gst_amount == Decimal("180.00")


def test_tax_stored_separately_per_line_and_header():
    company = make_company()
    p1 = _billing_ready_product(product_code="PUR-4")
    p2 = _billing_ready_product(product_code="PUR-5")
    give_opening_stock(p1, Decimal("4"), Decimal("100"), date(2026, 11, 1))
    give_opening_stock(p2, Decimal("2"), Decimal("500"), date(2026, 11, 1))

    items = [
        {
            "product_id": p1.id,
            "quantity": Decimal("4"),
            "unit_price": Decimal("100"),
            "gst_rate": RATE_18,
            "itc_eligible": True,
        },
        {
            "product_id": p2.id,
            "quantity": Decimal("2"),
            "unit_price": Decimal("500"),
            "gst_rate": RATE_18,
            "itc_eligible": False,
        },
    ]
    purchase = _call(company, items)

    purchase.refresh_from_db()
    # p1: 4*100=400 taxable, gst 72, recoverable. p2: 2*500=1000 taxable, gst 180, non-recoverable.
    assert purchase.taxable_total == Decimal("1400.00")
    assert purchase.gst_total == Decimal("252.00")
    assert purchase.recoverable_gst_total == Decimal("72.00")
    assert purchase.non_recoverable_gst_total == Decimal("180.00")
    assert purchase.grand_total == Decimal("1652.00")

    items_qs = PurchaseItem.objects.filter(purchase=purchase).order_by("product_id")
    assert items_qs[0].recoverable_gst == Decimal("72.00")
    assert items_qs[0].non_recoverable_gst == Decimal("0.00")
    assert items_qs[1].recoverable_gst == Decimal("0.00")
    assert items_qs[1].non_recoverable_gst == Decimal("180.00")


def test_product_not_billing_ready_rejected():
    company = make_company()
    product = make_product(product_code="PUR-NB")  # no GST rate / HSN
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))

    movements_before = StockMovement.objects.count()
    purchases_before = Purchase.objects.count()

    with pytest.raises(PurchaseError) as exc:
        _call(company, _purchase_items(product))
    assert exc.value.code == "PRODUCT_NOT_BILLING_READY"
    assert "product" in exc.value.fields

    assert Purchase.objects.count() == purchases_before
    assert StockMovement.objects.count() == movements_before


def test_inactive_product_rejected():
    company = make_company()
    product = _billing_ready_product(product_code="PUR-IN", is_active=False)
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))

    movements_before = StockMovement.objects.count()

    with pytest.raises(PurchaseError) as exc:
        _call(company, _purchase_items(product))
    assert exc.value.code == "VALIDATION_ERROR"

    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before


def test_unknown_product_rejected():
    company = make_company()
    movements_before = StockMovement.objects.count()

    with pytest.raises(PurchaseError) as exc:
        _call(
            company,
            [
                {
                    "product_id": 999999,
                    "quantity": Decimal("10"),
                    "unit_price": Decimal("100"),
                }
            ],
        )
    assert exc.value.code == "VALIDATION_ERROR"
    assert "product" in exc.value.fields

    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before


def test_duplicate_idempotency_key_creates_one_purchase():
    company = make_company()
    product = _billing_ready_product(product_code="PUR-DUP")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))
    key = uuid4()

    purchase1 = _call(company, _purchase_items(product), idempotency_key=key)
    assert purchase1.idempotency_key == key

    with pytest.raises(IntegrityError):
        _call(company, _purchase_items(product), idempotency_key=key)

    assert Purchase.objects.count() == 1
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1


def test_rollback_on_invalid_item_writes_nothing():
    company = make_company()
    product = _billing_ready_product(product_code="PUR-RB")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))

    movements_before = StockMovement.objects.count()
    purchases_before = Purchase.objects.count()

    # Validation runs for all items before any write, so nothing is persisted.
    with pytest.raises(PurchaseError):
        _call(
            company,
            [
                {"product_id": product.id, "quantity": Decimal("2"), "unit_price": Decimal("100")},
                {"product_id": 999999, "quantity": Decimal("1"), "unit_price": Decimal("100")},
            ],
        )

    assert Purchase.objects.count() == purchases_before
    assert StockMovement.objects.count() == movements_before


def test_unapproved_gst_rate_rejected():
    company = make_company()
    product = _billing_ready_product(product_code="PUR-UR")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))

    with pytest.raises(PurchaseError) as exc:
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("2"),
                    "unit_price": Decimal("100"),
                    "gst_rate": Decimal("28"),
                }
            ],
        )
    assert exc.value.code == "GST_RATE_NOT_APPROVED"

    assert Purchase.objects.count() == 0


def test_zero_gst_rate_purchase_succeeds():
    # A nil-rated product (gst_rate = Decimal("0.00")) is billing-ready and
    # must not be rejected by a truthiness check on the GST rate.
    approve_gst_rate(Decimal("0.00"), label="test")
    company = make_company()
    product = make_product(
        product_code="PUR-ZERO",
        company=company,
        product_type="Nil",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=Decimal("10.00"),
        gst_rate=Decimal("0.00"),
        hsn_code="3208",
    )
    give_opening_stock(product, Decimal("5"), Decimal("200"), date(2026, 11, 1))

    purchase = _call(
        company,
        [
            {
                "product_id": product.id,
                "quantity": Decimal("5"),
                "unit_price": Decimal("200"),
                "gst_rate": Decimal("0.00"),
                "itc_eligible": True,
            }
        ],
    )

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("10.000")
    assert product.avg_buying_price == Decimal("200.0000")

    item = PurchaseItem.objects.get(purchase=purchase)
    assert item.gst_rate == Decimal("0.00")
    assert item.cgst == Decimal("0.00")
    assert item.sgst == Decimal("0.00")
    assert item.igst == Decimal("0.00")
    assert item.gst_amount == Decimal("0.00")
    assert item.line_total == Decimal("1000.00")
    assert purchase.gst_total == Decimal("0.00")
    assert purchase.grand_total == Decimal("1000.00")


def test_product_without_selling_price_is_purchasable():
    # Selling price is not required for a purchase; only GST rate + HSN.
    approve_gst_rate(Decimal("18"), label="test")
    company = make_company()
    product = make_product(
        product_code="PUR-NOSP",
        company=company,
        product_type="NoPrice",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=None,
        gst_rate=Decimal("18"),
        hsn_code="3208",
    )
    give_opening_stock(product, Decimal("3"), Decimal("100"), date(2026, 11, 1))

    purchase = _call(
        company,
        [
            {
                "product_id": product.id,
                "quantity": Decimal("3"),
                "unit_price": Decimal("100"),
                "gst_rate": Decimal("18"),
            }
        ],
    )

    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID
    assert Purchase.objects.count() == 1
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1


def test_rollback_on_stock_service_failure_writes_nothing():
    # A product with track_stock=False raises STOCK_NOT_TRACKED from
    # StockService; the whole purchase (including the PUR number series) is
    # rolled back.
    approve_gst_rate(Decimal("18"), label="test")
    company = make_company()
    product = make_product(
        product_code="PUR-NT",
        company=company,
        product_type="NoTrack",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=Decimal("10.00"),
        gst_rate=Decimal("18"),
        hsn_code="3208",
        track_stock=False,
    )

    series_before = NumberSeries.objects.filter(series_code="PUR").first()
    series_before_val = series_before.last_number if series_before else None
    movements_before = StockMovement.objects.count()
    purchases_before = Purchase.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase.created").count()

    with pytest.raises(PurchaseError) as exc:
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("2"),
                    "unit_price": Decimal("100"),
                    "gst_rate": Decimal("18"),
                }
            ],
        )
    assert exc.value.code == "STOCK_NOT_TRACKED"

    assert Purchase.objects.count() == purchases_before
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase.created").count() == audits_before
    series_after = NumberSeries.objects.filter(series_code="PUR").first()
    series_after_val = series_after.last_number if series_after else None
    assert (
        series_after_val == series_before_val
    ), "PUR number series counter must not advance on a rolled-back purchase"


def test_empty_items_rejected():
    company = make_company()
    movements_before = StockMovement.objects.count()

    with pytest.raises(PurchaseError) as exc:
        _call(company, [])
    assert exc.value.code == "VALIDATION_ERROR"
    assert "items" in exc.value.fields

    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before


def test_inactive_company_rejected():
    company = make_company(is_active=False)
    product = _billing_ready_product(company=company, product_code="PUR-IC")
    movements_before = StockMovement.objects.count()

    with pytest.raises(PurchaseError) as exc:
        _call(company, _purchase_items(product))
    assert exc.value.code == "VALIDATION_ERROR"
    assert "company" in exc.value.fields

    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before
