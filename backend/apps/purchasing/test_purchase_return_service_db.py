"""Database tests for the purchase return service (T-404).

Covers blueprint 6.9, 6.10 and 7.3 (purchase_returns): provisional valuation at
the returned purchase line's inventory cost (open item 13.14), GST reversed in
proportion, company dues reduced, PR-series numbering, idempotency and atomic
rollback.

GST rates (5, 12, 18) and amounts are illustrative test data only.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError
from django.db.models import Sum
from testsupport.factories import (
    approve_gst_rate,
    billing_ready_product,
    give_opening_stock,
    make_company,
)

from apps.core.models import AppSettings, AuditLog
from apps.purchasing.models import (
    CompanyPayment,
    Purchase,
    PurchaseItem,
    PurchaseReturn,
    PurchaseReturnItem,
)
from apps.purchasing.services import (
    CompanyPaymentError,
    CompanyPaymentService,
    PurchaseReturnError,
    PurchaseReturnService,
    PurchaseService,
)
from apps.stock.models import MovementType, StockMovement

pytestmark = pytest.mark.db

RATE_18 = Decimal("18")
PURCHASE_DATE = date(2026, 11, 5)
RETURN_DATE = date(2026, 11, 6)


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


def _make_purchase(
    company, product, idempotency_key=None, purchase_date=PURCHASE_DATE, **item_overrides
):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    items = _purchase_items(product, **item_overrides)
    return PurchaseService.create_purchase(
        company=company,
        supplier_invoice_no="SI-RET",
        supplier_state="29",
        purchase_date=purchase_date,
        notes="",
        items=items,
        request=None,
        idempotency_key=idempotency_key or uuid4(),
    )


def _return_items(purchase_item, quantity="5"):
    return [
        {
            "product_id": purchase_item.product_id,
            "quantity": Decimal(quantity),
            "purchase_item_id": purchase_item.id,
        }
    ]


def _call(company, items, idempotency_key=None, return_date=RETURN_DATE, reason=""):
    return PurchaseReturnService.create_purchase_return(
        company=company,
        return_date=return_date,
        reason=reason,
        items=items,
        request=None,
        idempotency_key=idempotency_key or uuid4(),
    )


def test_purchase_return_recoverable_reverses_gst_and_revalues_average():
    # Opening 10 @ 300 -> avg 300; purchase 10 @ 400 recoverable 18%
    # -> cost 400, avg (10*300 + 10*400)/20 = 350, qty 20.
    # Return 5 tins @ cost 400 -> avg (20*350 - 5*400)/15 = 333.3333, qty 15.
    company = make_company()
    product = _billing_ready_product(product_code="RET-1")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    purchase = _make_purchase(company, product)
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("20.000")
    assert product.avg_buying_price == Decimal("350.0000")

    purchase_item = PurchaseItem.objects.get(purchase=purchase)
    purchase_return = _call(company, _return_items(purchase_item))

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("15.000")
    assert product.avg_buying_price == Decimal("333.3333")

    # GST reversed in proportion: half of taxable 4000 and GST 720.
    assert purchase_return.taxable_total == Decimal("2000.00")
    assert purchase_return.gst_total == Decimal("360.00")
    assert purchase_return.recoverable_gst_reversed == Decimal("360.00")
    assert purchase_return.non_recoverable_gst_reversed == Decimal("0.00")
    assert purchase_return.total == Decimal("2360.00")
    assert purchase_return.return_no.startswith("PR/261106/")

    item = PurchaseReturnItem.objects.get(purchase_return=purchase_return)
    assert item.quantity == Decimal("5.000")
    assert item.taxable_value == Decimal("2000.00")
    assert item.gst_amount == Decimal("360.00")
    assert item.valuation_cost_per_unit == Decimal("400.0000")
    assert item.line_total == Decimal("2360.00")

    assert (
        StockMovement.objects.filter(
            product=product, movement_type=MovementType.PURCHASE_RETURN
        ).count()
        == 1
    )
    assert AuditLog.objects.filter(action="purchase_return.created").count() == 1


def test_purchase_return_non_recoverable_reverses_non_recoverable_gst():
    # Opening 10 @ 300 -> avg 300; purchase 10 @ 300 non-recoverable 18%
    # -> cost 354, avg (10*300 + 10*354)/20 = 327, qty 20.
    # Return 5 tins @ cost 354 -> avg (20*327 - 5*354)/15 = 310.0000.
    company = make_company()
    product = _billing_ready_product(product_code="RET-2")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    _make_purchase(company, product, unit_price="300", itc_eligible=False)
    purchase = Purchase.objects.order_by("id").last()
    purchase_item = PurchaseItem.objects.get(purchase=purchase)

    purchase_return = _call(company, _return_items(purchase_item))

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("15.000")
    assert product.avg_buying_price == Decimal("318.0000")
    assert purchase_return.recoverable_gst_reversed == Decimal("0.00")
    # GST 540 reversed half: non-recoverable 270.
    assert purchase_return.non_recoverable_gst_reversed == Decimal("270.00")
    assert purchase_return.total == Decimal("1770.00")  # taxable 1500 + gst 270


def test_return_exceeds_remaining_purchase_item_quantity_rejected():
    company = make_company()
    product = _billing_ready_product(product_code="RET-3")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    purchase = _make_purchase(company, product)
    purchase_item = PurchaseItem.objects.get(purchase=purchase)  # quantity 10

    # First return 6 tins.
    _call(company, _return_items(purchase_item, quantity="6"))
    # Remaining is 4; returning 6 again must be rejected.
    with pytest.raises(PurchaseReturnError) as exc:
        _call(company, _return_items(purchase_item, quantity="6"))
    assert exc.value.code == "VALIDATION_ERROR"
    assert "purchase_item" in exc.value.fields

    assert PurchaseReturn.objects.count() == 1


def test_insufficient_stock_rejected():
    # Return quantity cannot exceed the purchased quantity (calc-level guard).
    company = make_company()
    product = _billing_ready_product(product_code="RET-4")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))
    purchase = _make_purchase(company, product, quantity="1")
    purchase_item = PurchaseItem.objects.get(purchase=purchase)

    movements_before = StockMovement.objects.count()
    returns_before = PurchaseReturn.objects.count()
    with pytest.raises(PurchaseReturnError) as exc:
        _call(company, _return_items(purchase_item, quantity="5"))
    assert exc.value.code == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == returns_before
    assert StockMovement.objects.count() == movements_before


def test_unknown_product_rejected():
    company = make_company()
    movements_before = StockMovement.objects.count()
    with pytest.raises(PurchaseReturnError) as exc:
        _call(
            company,
            [
                {
                    "product_id": 999999,
                    "quantity": Decimal("5"),
                    "purchase_item_id": None,
                    "unit_price": Decimal("100"),
                }
            ],
        )
    assert exc.value.code == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == 0
    assert StockMovement.objects.count() == movements_before


def test_inactive_company_rejected():
    company = make_company(is_active=False)
    product = _billing_ready_product(company=company, product_code="RET-IC")
    movements_before = StockMovement.objects.count()
    with pytest.raises(PurchaseReturnError) as exc:
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("2"),
                    "purchase_item_id": None,
                    "unit_price": Decimal("100"),
                }
            ],
        )
    assert exc.value.code == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == 0
    assert StockMovement.objects.count() == movements_before


def test_duplicate_idempotency_key_creates_one_return():
    company = make_company()
    product = _billing_ready_product(product_code="RET-DUP")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    purchase = _make_purchase(company, product)
    purchase_item = PurchaseItem.objects.get(purchase=purchase)
    key = uuid4()

    ret1 = _call(company, _return_items(purchase_item), idempotency_key=key)
    assert ret1.idempotency_key == key

    with pytest.raises(IntegrityError):
        _call(company, _return_items(purchase_item), idempotency_key=key)

    assert PurchaseReturn.objects.count() == 1
    assert (
        StockMovement.objects.filter(
            product=product, movement_type=MovementType.PURCHASE_RETURN
        ).count()
        == 1
    )


def test_rollback_on_failure_writes_nothing():
    company = make_company()
    product = _billing_ready_product(product_code="RET-RB")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))
    _make_purchase(company, product)

    movements_before = StockMovement.objects.count()
    returns_before = PurchaseReturn.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase_return.created").count()

    # Referencing an unknown purchase item must roll back everything.
    with pytest.raises(PurchaseReturnError):
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("2"),
                    "purchase_item_id": 999999,
                }
            ],
        )

    assert PurchaseReturn.objects.count() == returns_before
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase_return.created").count() == audits_before


def test_purchase_return_reduces_company_dues():
    # A purchase return reduces the company's outstanding dues used by
    # CompanyPaymentService.
    company = make_company()
    product = _billing_ready_product(product_code="RET-DUES")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    _make_purchase(company, product)  # grand_total 4720
    purchase = Purchase.objects.order_by("id").last()

    dues_before = _company_dues(company)
    purchase_return = _call(company, _return_items(PurchaseItem.objects.get(purchase=purchase)))
    dues_after = _company_dues(company)
    assert dues_after == dues_before - purchase_return.total


def _company_dues(company):
    total_purchases = Purchase.objects.filter(company=company).aggregate(total=Sum("grand_total"))[
        "total"
    ] or Decimal("0")
    total_payments = CompanyPayment.objects.filter(company=company).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    total_returns = PurchaseReturn.objects.filter(company=company).aggregate(total=Sum("total"))[
        "total"
    ] or Decimal("0")
    return total_purchases - total_payments - total_returns


def test_no_return_or_audit_after_rejected_request():
    product = _billing_ready_product(product_code="RET-NONE")
    company = product.company
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase_return.created").count()

    # Non-referenced return without a unit price is rejected.
    with pytest.raises(PurchaseReturnError):
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("2"),
                    "purchase_item_id": None,
                }
            ],
        )

    assert PurchaseReturn.objects.count() == 0
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase_return.created").count() == audits_before


def test_purchase_return_model_shape():
    company = make_company()
    product = _billing_ready_product(product_code="RET-SMOKE")
    give_opening_stock(product, Decimal("5"), Decimal("200"), date(2026, 11, 1))
    purchase = _make_purchase(company, product)
    purchase_return = _call(company, _return_items(PurchaseItem.objects.get(purchase=purchase)))
    fetched = PurchaseReturn.objects.get(pk=purchase_return.id)
    assert fetched.return_no == purchase_return.return_no
    assert fetched.company_id == company.id
    assert fetched.items.count() == 1
    assert PurchaseReturnItem.objects.get(purchase_return=purchase_return).product_id == product.id


def test_non_referenced_return_values_at_average_cost():
    # Non-referenced return: valued at product.avg_buying_price (current average),
    # GST computed from gst_rate/itc_eligible, stock reduced, average preserved.
    company = make_company()
    product = _billing_ready_product(product_code="RET-NREF")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    product.refresh_from_db()
    assert product.avg_buying_price == Decimal("300.0000")

    movements_before = StockMovement.objects.count()
    purchase_return = _call(
        company,
        [
            {
                "product_id": product.id,
                "quantity": Decimal("5"),
                "purchase_item_id": None,
                "unit_price": Decimal("400"),
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
    )

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("5.000")
    assert product.avg_buying_price == Decimal("300.0000")
    assert purchase_return.taxable_total == Decimal("2000.00")
    assert purchase_return.gst_total == Decimal("360.00")
    assert purchase_return.recoverable_gst_reversed == Decimal("360.00")
    assert purchase_return.non_recoverable_gst_reversed == Decimal("0.00")
    assert purchase_return.total == Decimal("2360.00")
    assert purchase_return.return_no.startswith("PR/261106/")
    item = PurchaseReturnItem.objects.get(purchase_return=purchase_return)
    assert item.valuation_cost_per_unit == Decimal("300.0000")
    assert item.line_total == Decimal("2360.00")
    assert StockMovement.objects.count() == movements_before + 1
    assert AuditLog.objects.filter(action="purchase_return.created").count() == 1


def test_dues_reduction_then_payment_up_to_reduced_dues():
    # Dues = purchases - payments - returns. A return reduces dues; payment up to
    # the reduced dues succeeds; paying above reduced dues fails PAYMENT_EXCEEDS_DUE.
    company = make_company()
    product = _billing_ready_product(product_code="RET-DUES2")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    purchase = _make_purchase(company, product)  # grand_total 4720
    purchase_item = PurchaseItem.objects.get(purchase=purchase)

    def dues():
        total_purchases = Purchase.objects.filter(company=company).aggregate(
            total=Sum("grand_total")
        )["total"] or Decimal("0")
        total_payments = CompanyPayment.objects.filter(company=company).aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0")
        total_returns = PurchaseReturn.objects.filter(company=company).aggregate(
            total=Sum("total")
        )["total"] or Decimal("0")
        return total_purchases - total_payments - total_returns

    assert dues() == Decimal("4720.00")
    purchase_return = _call(company, _return_items(purchase_item))  # total 2360
    assert dues() == Decimal("4720.00") - purchase_return.total  # 2360

    # Pay up to reduced dues -> OK, dues reach zero.
    CompanyPaymentService.record_payment(
        company=company,
        amount=dues(),
        payment_date=RETURN_DATE,
        mode="CASH",
        reference="",
        note="",
        request=None,
        idempotency_key=uuid4(),
    )
    assert dues() == Decimal("0.00")

    # Pay above reduced dues -> PAYMENT_EXCEEDS_DUE, nothing written.
    movements_before = StockMovement.objects.count()
    returns_before = PurchaseReturn.objects.count()
    payments_before = CompanyPayment.objects.count()
    with pytest.raises(CompanyPaymentError) as exc:
        CompanyPaymentService.record_payment(
            company=company,
            amount=Decimal("0.01"),
            payment_date=RETURN_DATE,
            mode="CASH",
            reference="",
            note="",
            request=None,
            idempotency_key=uuid4(),
        )
    assert exc.value.code == "PAYMENT_EXCEEDS_DUE"
    assert dues() == Decimal("0.00")
    assert StockMovement.objects.count() == movements_before
    assert PurchaseReturn.objects.count() == returns_before
    assert CompanyPayment.objects.count() == payments_before


def test_full_return_to_zero_preserves_average():
    # Returning all remaining units leaves qty_on_hand == 0 and preserves the average.
    company = make_company()
    product = _billing_ready_product(product_code="RET-ZERO")
    give_opening_stock(product, Decimal("3"), Decimal("300"), date(2026, 11, 1))
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("3.000")
    assert product.avg_buying_price == Decimal("300.0000")

    movements_before = StockMovement.objects.count()
    purchase_return = _call(
        company,
        [
            {
                "product_id": product.id,
                "quantity": Decimal("3"),
                "purchase_item_id": None,
                "unit_price": Decimal("400"),
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
    )

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("0.000")
    assert product.avg_buying_price == Decimal("300.0000")
    assert purchase_return.total == Decimal("1416.00")  # taxable 1200 + gst 216
    assert StockMovement.objects.count() == movements_before + 1


def test_return_exceeds_stock_value_rolls_back():
    # Returning more quantity than on hand (non-referenced path has no purchase
    # line cap) exhausts stock value and is rejected with a full rollback.
    company = make_company()
    product = _billing_ready_product(product_code="RET-OVER")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))

    movements_before = StockMovement.objects.count()
    returns_before = PurchaseReturn.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase_return.created").count()
    with pytest.raises(PurchaseReturnError) as exc:
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("5"),
                    "purchase_item_id": None,
                    "unit_price": Decimal("400"),
                    "gst_rate": RATE_18,
                    "itc_eligible": True,
                }
            ],
        )
    assert exc.value.code == "INSUFFICIENT_STOCK"
    assert PurchaseReturn.objects.count() == returns_before
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase_return.created").count() == audits_before


def test_line_total_overflow_rejected():
    # A line/header total beyond MAX_MONEY is rejected before any row is created.
    company = make_company()
    product = _billing_ready_product(product_code="RET-OVF")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))

    movements_before = StockMovement.objects.count()
    returns_before = PurchaseReturn.objects.count()
    with pytest.raises(PurchaseReturnError) as exc:
        _call(
            company,
            [
                {
                    "product_id": product.id,
                    "quantity": Decimal("1"),
                    "purchase_item_id": None,
                    "unit_price": Decimal("999999999999.99"),
                    "gst_rate": RATE_18,
                    "itc_eligible": True,
                }
            ],
        )
    assert exc.value.code == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == returns_before
    assert StockMovement.objects.count() == movements_before
