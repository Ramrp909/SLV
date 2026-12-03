"""Database tests for company payments and dues (T-403).

Company dues are computed as purchases total minus company payments (no stored
dues column on Company). Payments split across the oldest unpaid purchases and
cannot exceed outstanding dues (PAYMENT_EXCEEDS_DUE).

GST rates (18) and amounts are illustrative test data only.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError
from django.test import TransactionTestCase
from testsupport.factories import (
    approve_gst_rate,
    billing_ready_product,
    ensure_seed_data,
    give_opening_stock,
    make_company,
)

from apps.core.models import AppSettings, AuditLog
from apps.purchasing.models import CompanyPayment, Purchase
from apps.purchasing.services import CompanyPaymentError, CompanyPaymentService, PurchaseService

pytestmark = pytest.mark.db

RATE_18 = Decimal("18")
PURCHASE_DATE = date(2026, 11, 5)
PAYMENT_DATE = date(2026, 11, 10)


def _billing_ready_product(company, **overrides):
    approve_gst_rate(RATE_18, label="test")
    defaults = {"gst_rate": RATE_18, "hsn_code": "3208", "company": company}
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


def _create_purchase(company, product, idempotency_key=None):
    """Create a purchase via PurchaseService and return it."""
    AppSettings.objects.filter(pk=1).update(state_code="29")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    items = _purchase_items(product)
    return PurchaseService.create_purchase(
        company=company,
        supplier_invoice_no="SI-PAY-1",
        supplier_state="29",
        purchase_date=PURCHASE_DATE,
        notes="",
        items=items,
        request=None,
        idempotency_key=idempotency_key or uuid4(),
    )


def _pay(
    company,
    amount,
    payment_date=PAYMENT_DATE,
    mode="BANK",
    reference="",
    note="",
    idempotency_key=None,
):
    return CompanyPaymentService.record_payment(
        company=company,
        amount=Decimal(amount),
        payment_date=payment_date,
        mode=mode,
        reference=reference,
        note=note,
        request=None,
        idempotency_key=idempotency_key or uuid4(),
    )


def _outstanding(company):
    """Compute company dues = sum(grand_total) - sum(payment amount)."""
    from django.db.models import Sum

    purchases = Purchase.objects.filter(company=company).aggregate(t=Sum("grand_total"))[
        "t"
    ] or Decimal("0")
    payments = CompanyPayment.objects.filter(company=company).aggregate(t=Sum("amount"))[
        "t"
    ] or Decimal("0")
    return purchases - payments


def _audit_count():
    return AuditLog.objects.filter(action="company_payment.created").count()


def test_full_payment_marks_purchase_paid():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-1")
    purchase = _create_purchase(company, product)

    audits_before = _audit_count()
    allocations = _pay(company, purchase.grand_total)

    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.PAID
    assert purchase.paid_amount == purchase.grand_total
    assert len(allocations) == 1
    assert allocations[0].amount == purchase.grand_total
    assert allocations[0].purchase_id == purchase.id
    assert CompanyPayment.objects.filter(company=company).count() == 1
    assert _outstanding(company) == Decimal("0")
    assert _audit_count() == audits_before + 1


def test_partial_payment_marks_purchase_partial():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-2")
    purchase = _create_purchase(company, product)

    amount = purchase.grand_total / 2
    allocations = _pay(company, amount)

    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.PARTIAL
    assert purchase.paid_amount == amount
    assert allocations[0].amount == amount
    assert _outstanding(company) == purchase.grand_total - amount


def test_payment_split_across_oldest_purchases_first():
    company = make_company()
    p1 = _billing_ready_product(company, product_code="PAY-3a")
    p2 = _billing_ready_product(company, product_code="PAY-3b")
    pur1 = _create_purchase(company, p1)  # grand_total 4720, purchase_date 2026-11-05
    pur2 = _create_purchase(company, p2, idempotency_key=uuid4())
    # Second purchase same date; ordering falls back to id, pur1 < pur2.

    # Pay enough to cover pur1 fully and part of pur2.
    amount = pur1.grand_total + (pur2.grand_total / 2)
    allocations = _pay(company, amount)

    pur1.refresh_from_db()
    pur2.refresh_from_db()
    assert pur1.payment_status == Purchase.PaymentStatus.PAID
    assert pur1.paid_amount == pur1.grand_total
    assert pur2.payment_status == Purchase.PaymentStatus.PARTIAL
    assert pur2.paid_amount == pur2.grand_total / 2

    # Allocations: pur1 gets full, pur2 gets the rest.
    assert len(allocations) == 2
    assert allocations[0].purchase_id == pur1.id
    assert allocations[0].amount == pur1.grand_total
    assert allocations[1].purchase_id == pur2.id
    assert allocations[1].amount == pur2.grand_total / 2
    assert _outstanding(company) == pur2.grand_total / 2


def test_payment_split_orders_by_purchase_date_first():
    """Older purchase_date is paid first even when it has a higher id."""
    company = make_company()
    p1 = _billing_ready_product(company, product_code="PAY-4a")
    p2 = _billing_ready_product(company, product_code="PAY-4b")
    # p2 purchased on an earlier date but created second (higher id).
    pur2 = _create_purchase(company, p2)
    Purchase.objects.filter(pk=pur2.id).update(purchase_date=date(2026, 11, 4))
    pur2 = Purchase.objects.get(pk=pur2.id)
    pur1 = _create_purchase(company, p1)  # purchase_date 2026-11-05, lower id

    # Pay enough to cover only the earlier-dated purchase (pur2 at 2026-11-04).
    allocations = _pay(company, pur2.grand_total)

    pur2.refresh_from_db()
    pur1.refresh_from_db()
    assert pur2.payment_status == Purchase.PaymentStatus.PAID
    assert pur1.payment_status == Purchase.PaymentStatus.UNPAID
    assert len(allocations) == 1
    assert allocations[0].purchase_id == pur2.id


def test_payment_exceeds_dues_rejected():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-5")
    purchase = _create_purchase(company, product)

    with pytest.raises(CompanyPaymentError) as exc:
        _pay(company, purchase.grand_total + Decimal("100"))
    assert exc.value.code == "PAYMENT_EXCEEDS_DUE"
    assert "outstanding_dues" in exc.value.fields

    # Nothing written.
    assert CompanyPayment.objects.count() == 0
    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID
    assert purchase.paid_amount == Decimal("0")
    assert _audit_count() == 0


def test_payment_equals_dues_all_paid():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-6")
    purchase = _create_purchase(company, product)

    _pay(company, purchase.grand_total)

    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.PAID
    assert purchase.paid_amount == purchase.grand_total
    assert _outstanding(company) == Decimal("0")


def test_zero_amount_rejected():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-7")
    _create_purchase(company, product)

    with pytest.raises(CompanyPaymentError) as exc:
        _pay(company, Decimal("0"))
    assert exc.value.code == "VALIDATION_ERROR"


def test_negative_amount_rejected():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-8")
    _create_purchase(company, product)

    with pytest.raises(CompanyPaymentError) as exc:
        _pay(company, Decimal("-50"))
    assert exc.value.code == "VALIDATION_ERROR"


def test_inactive_company_rejected():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-9")
    purchase = _create_purchase(company, product)
    # Deactivate the company after the purchase exists.
    company.is_active = False
    company.save(update_fields=["is_active", "updated_at"])

    with pytest.raises(CompanyPaymentError) as exc:
        _pay(company, Decimal("100"))
    assert exc.value.code == "VALIDATION_ERROR"
    assert "company" in exc.value.fields

    # Nothing written.
    assert CompanyPayment.objects.count() == 0
    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID


def test_no_payment_or_audit_after_rejected_request():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-10")
    purchase = _create_purchase(company, product)

    payments_before = CompanyPayment.objects.count()
    audits_before = _audit_count()
    try:
        _pay(company, purchase.grand_total + Decimal("1000"))
    except CompanyPaymentError:
        pass
    assert CompanyPayment.objects.count() == payments_before
    assert _audit_count() == audits_before
    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID
    assert purchase.paid_amount == Decimal("0")


def test_outstanding_dues_decreases_after_payment():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-11")
    purchase = _create_purchase(company, product)

    before = _outstanding(company)
    assert before == purchase.grand_total

    half = purchase.grand_total / 2
    _pay(company, half)
    assert _outstanding(company) == before - half

    _pay(company, purchase.grand_total - half)
    assert _outstanding(company) == Decimal("0")


def test_duplicate_idempotency_key_creates_one_allocation():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-12")
    purchase = _create_purchase(company, product)
    key = uuid4()

    allocations1 = _pay(company, purchase.grand_total / 2, idempotency_key=key)
    assert len(allocations1) == 1

    with pytest.raises(IntegrityError):
        _pay(company, purchase.grand_total / 2, idempotency_key=key)

    assert CompanyPayment.objects.count() == 1
    purchase.refresh_from_db()
    assert purchase.paid_amount == purchase.grand_total / 2
    assert purchase.payment_status == Purchase.PaymentStatus.PARTIAL


def test_payment_reference_and_mode_stored():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-13")
    purchase = _create_purchase(company, product)

    _pay(
        company,
        purchase.grand_total,
        mode="UPI",
        reference="UPI-REF-123",
        note="Supplier advance",
    )

    cp = CompanyPayment.objects.get()
    assert cp.mode == "UPI"
    assert cp.reference == "UPI-REF-123"
    assert cp.note == "Supplier advance"
    assert cp.payment_date == PAYMENT_DATE
    assert cp.purchase_id == purchase.id


def test_audit_entry_records_outstanding_dues():
    company = make_company()
    product = _billing_ready_product(company, product_code="PAY-14")
    purchase = _create_purchase(company, product)

    audits_before = _audit_count()
    _pay(company, purchase.grand_total)

    assert _audit_count() == audits_before + 1
    audit = AuditLog.objects.filter(action="company_payment.created").latest("timestamp")
    assert audit.after_json["outstanding_dues_before"] == str(purchase.grand_total)
    assert audit.after_json["outstanding_dues_after"] == "0.00"
    assert len(audit.after_json["allocations"]) == 1
    assert audit.after_json["allocations"][0]["amount"] == str(purchase.grand_total)


class CompanyPaymentServiceTransactionTestCase(TransactionTestCase):
    """record_payment must work when called directly with no outer transaction."""

    def setUp(self):
        ensure_seed_data()

    def tearDown(self):
        ensure_seed_data()

    def test_record_payment_without_outer_transaction(self):
        from apps.core.models import AppSettings

        AppSettings.objects.filter(pk=1).update(state_code="29")
        company = make_company()
        product = _billing_ready_product(company, product_code="PAY-TXN")
        purchase = _create_purchase(company, product)

        allocations = CompanyPaymentService.record_payment(
            company=company,
            amount=purchase.grand_total,
            payment_date=PAYMENT_DATE,
            mode="BANK",
            reference="",
            note="",
            request=None,
            idempotency_key=uuid4(),
        )

        purchase.refresh_from_db()
        assert purchase.payment_status == Purchase.PaymentStatus.PAID
        assert purchase.paid_amount == purchase.grand_total
        assert len(allocations) == 1
        assert CompanyPayment.objects.filter(company=company).count() == 1
