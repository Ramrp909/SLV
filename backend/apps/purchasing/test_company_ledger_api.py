"""API tests for GET /api/v1/companies/{id}/ledger/ (T-405).

GST rates and amounts are illustrative test data only.
Company-wise sales and profit are not yet sourced from invoices (T-1102) and
are reported as zero pending that work.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import (
    approve_gst_rate,
    billing_ready_product,
    give_opening_stock,
    make_company,
)

from apps.core.models import AppSettings
from apps.purchasing.models import CompanyPayment, Purchase, PurchaseReturn
from apps.purchasing.services import (
    CompanyPaymentService,
    PurchaseReturnService,
    PurchaseService,
)

pytestmark = pytest.mark.api

LEDGER_URL_TEMPLATE = "/api/v1/companies/{}/ledger/"

RATE_18 = Decimal("18")
PURCHASE_DATE = date(2026, 11, 5)
PAYMENT_DATE = date(2026, 11, 10)
RETURN_DATE = date(2026, 11, 12)
OPENING_DATE = date(2026, 11, 1)


def _billing_ready_product(**overrides):
    approve_gst_rate(Decimal("18"), label="test")
    defaults = {"gst_rate": Decimal("18"), "hsn_code": "3208"}
    defaults.update(overrides)
    return billing_ready_product(**defaults)


def _create_purchase(company, product, key, quantity=Decimal("10"), unit_price=Decimal("400")):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    return PurchaseService.create_purchase(
        company=company,
        supplier_invoice_no="SI-LED-1",
        supplier_state="29",
        purchase_date=PURCHASE_DATE,
        notes="",
        items=[
            {
                "product_id": product.id,
                "quantity": quantity,
                "unit_price": unit_price,
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
        request=None,
        idempotency_key=key,
    )


def _ledger_url(company_id):
    return LEDGER_URL_TEMPLATE.format(company_id)


def test_401_without_authentication():
    response = APIClient().get(_ledger_url(1))
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_unknown_company_404(api_client):
    response = api_client.get(_ledger_url(999999))
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_ledger_empty_company(api_client):
    company = make_company()
    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()
    assert data["company"] == company.id
    assert data["company_name"] == company.name
    assert data["purchases_total"] == "0.00"
    assert data["payments_total"] == "0.00"
    assert data["purchase_returns_total"] == "0.00"
    assert data["outstanding_dues"] == "0.00"
    assert data["stock_units"] == "0.000"
    assert data["stock_value"] == "0.00"
    # Company-wise sales and profit are not yet sourced from invoices (T-1102).
    assert data["sales_total"] == "0.00"
    assert data["gross_profit"] == "0.00"
    assert data["profit_after_commission"] == "0.00"
    assert data["net_profit"] == "0.00"
    assert data["profit_complete"] is True


def test_ledger_dues_reconcile_purchases_payments_returns(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="LED-PAY-1", company=company)
    give_opening_stock(product, Decimal("10"), Decimal("300"), OPENING_DATE)
    purchase = _create_purchase(company, product, uuid4())

    amount_paid = purchase.grand_total / Decimal("2")
    key_pay = uuid4()
    CompanyPaymentService.record_payment(
        company=company,
        amount=amount_paid,
        payment_date=PAYMENT_DATE,
        mode="BANK",
        reference="REF-1",
        note="Part payment",
        request=None,
        idempotency_key=key_pay,
    )

    purchase_item = purchase.items.first()
    key_ret = uuid4()
    purchase_return = PurchaseReturnService.create_purchase_return(
        company=company,
        return_date=RETURN_DATE,
        reason="Damaged goods",
        items=[
            {
                "product_id": product.id,
                "quantity": Decimal("2"),
                "purchase_item_id": purchase_item.id,
                "unit_price": purchase_item.unit_price,
            }
        ],
        request=None,
        idempotency_key=key_ret,
    )

    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()

    assert data["company"] == company.id
    assert data["company_name"] == company.name
    assert data["purchases_total"] == str(purchase.grand_total)
    assert data["payments_total"] == str(amount_paid)
    assert data["purchase_returns_total"] == str(purchase_return.total)

    expected_dues = purchase.grand_total - amount_paid - purchase_return.total
    assert data["outstanding_dues"] == str(expected_dues)

    # Stock reflects the opening stock plus the purchase, net of the return.
    product.refresh_from_db()
    expected_units = product.qty_on_hand
    expected_value = (
        (product.qty_on_hand * product.avg_buying_price)
        if product.avg_buying_price is not None
        else Decimal("0")
    )
    assert data["stock_units"] == str(expected_units)
    assert data["stock_value"] == str(expected_value.quantize(Decimal("0.01")))

    assert data["sales_total"] == "0.00"
    assert data["gross_profit"] == "0.00"
    assert data["profit_after_commission"] == "0.00"
    assert data["net_profit"] == "0.00"
    assert data["profit_complete"] is True

    # Money is returned as strings.
    for field in (
        "purchases_total",
        "payments_total",
        "purchase_returns_total",
        "outstanding_dues",
        "stock_value",
        "sales_total",
        "gross_profit",
        "profit_after_commission",
        "net_profit",
    ):
        assert isinstance(data[field], str), field


def test_ledger_stock_value_from_opening_stock_only(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="LED-STOCK-1", company=company)
    give_opening_stock(product, Decimal("10"), Decimal("300"), OPENING_DATE)

    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()

    assert data["purchases_total"] == "0.00"
    assert data["payments_total"] == "0.00"
    assert data["purchase_returns_total"] == "0.00"
    assert data["outstanding_dues"] == "0.00"
    assert data["stock_units"] == "10.000"
    assert data["stock_value"] == "3000.00"


def test_ledger_payments_use_service_aggregate(api_client):
    """Dues use the same purchases - payments - returns aggregate as T-403/T-404."""
    company = make_company()
    product = _billing_ready_product(product_code="LED-AGG-1", company=company)
    purchase = _create_purchase(company, product, uuid4())

    key_pay = uuid4()
    CompanyPaymentService.record_payment(
        company=company,
        amount=purchase.grand_total,
        payment_date=PAYMENT_DATE,
        mode="UPI",
        reference="REF-2",
        note="Full payment",
        request=None,
        idempotency_key=key_pay,
    )

    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()
    assert data["purchases_total"] == str(purchase.grand_total)
    assert data["payments_total"] == str(purchase.grand_total)
    assert data["purchase_returns_total"] == "0.00"
    assert data["outstanding_dues"] == "0.00"
    assert CompanyPayment.objects.filter(company=company).count() == 1
    assert Purchase.objects.filter(company=company).count() == 1
    assert PurchaseReturn.objects.filter(company=company).count() == 0


def test_multi_product_stock_valuation_including_null_avg_cost(api_client):
    """Stock value sums qty x avg_buying_price across products, skipping
    products with avg_buying_price=None; fractional costs round via q2."""
    company = make_company()
    # Product A: opening stock 10 at 300.00 -> value 3000.00, units 10.000
    product_a = _billing_ready_product(product_code="LED-MULTI-A", company=company)
    give_opening_stock(product_a, Decimal("10"), Decimal("300.00"), OPENING_DATE)
    # Product B: opening stock 5 at 450.50 -> value 2252.50, units 5.000 (fractional cost)
    product_b = _billing_ready_product(product_code="LED-MULTI-B", company=company)
    give_opening_stock(product_b, Decimal("5"), Decimal("450.50"), OPENING_DATE)
    # Product C: no stock history, avg_buying_price None -> excluded from stock value
    _billing_ready_product(product_code="LED-MULTI-C", company=company)

    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()

    assert data["stock_units"] == "15.000"
    assert data["stock_value"] == "5252.50"
    assert data["purchases_total"] == "0.00"
    assert data["outstanding_dues"] == "0.00"


def test_cross_company_isolation(api_client):
    """Another company's purchases/payments/returns/stock do not affect this
    company's ledger."""
    company_a = make_company()
    company_b = make_company()

    product_a = _billing_ready_product(product_code="LED-ISO-A", company=company_a)
    give_opening_stock(product_a, Decimal("10"), Decimal("300.00"), OPENING_DATE)
    purchase_a = _create_purchase(company_a, product_a, uuid4())

    key_pay_a = uuid4()
    CompanyPaymentService.record_payment(
        company=company_a,
        amount=purchase_a.grand_total,
        payment_date=PAYMENT_DATE,
        mode="UPI",
        reference="REF-A",
        note="Full payment",
        request=None,
        idempotency_key=key_pay_a,
    )

    # Company B: its own purchase (no payment) and stock (must not leak into A).
    product_b = _billing_ready_product(product_code="LED-ISO-B", company=company_b)
    give_opening_stock(product_b, Decimal("4"), Decimal("100.00"), OPENING_DATE)
    purchase_b = _create_purchase(company_b, product_b, uuid4())

    # Refresh stock rows after all operations (purchases add stock via StockService).
    product_a.refresh_from_db()
    product_b.refresh_from_db()
    expected_units_a = product_a.qty_on_hand
    expected_value_a = (
        (product_a.qty_on_hand * product_a.avg_buying_price)
        if product_a.avg_buying_price is not None
        else Decimal("0")
    )
    expected_units_b = product_b.qty_on_hand
    expected_value_b = (
        (product_b.qty_on_hand * product_b.avg_buying_price)
        if product_b.avg_buying_price is not None
        else Decimal("0")
    )

    response_a = api_client.get(_ledger_url(company_a.id))
    assert response_a.status_code == status.HTTP_200_OK, response_a.content
    data_a = response_a.json()
    assert data_a["company"] == company_a.id
    assert data_a["purchases_total"] == str(purchase_a.grand_total)
    assert data_a["payments_total"] == str(purchase_a.grand_total)
    assert data_a["outstanding_dues"] == "0.00"
    assert data_a["stock_units"] == str(expected_units_a)
    assert data_a["stock_value"] == str(expected_value_a.quantize(Decimal("0.01")))

    response_b = api_client.get(_ledger_url(company_b.id))
    assert response_b.status_code == status.HTTP_200_OK, response_b.content
    data_b = response_b.json()
    assert data_b["company"] == company_b.id
    assert data_b["purchases_total"] == str(purchase_b.grand_total)
    assert data_b["payments_total"] == "0.00"
    assert data_b["outstanding_dues"] == str(purchase_b.grand_total)
    assert data_b["stock_units"] == str(expected_units_b)
    assert data_b["stock_value"] == str(expected_value_b.quantize(Decimal("0.01")))


def test_deactivated_company_historical_ledger_access(api_client):
    """A deactivated company can still be read historically (no overpayment
    gate on a read-only ledger)."""
    company = make_company()
    product = _billing_ready_product(product_code="LED-DEACT-1", company=company)
    purchase = _create_purchase(company, product, uuid4())

    company.is_active = False
    company.save(update_fields=["is_active", "updated_at"])

    response = api_client.get(_ledger_url(company.id))
    assert response.status_code == status.HTTP_200_OK, response.content
    data = response.json()
    assert data["company"] == company.id
    assert data["purchases_total"] == str(purchase.grand_total)
    assert data["outstanding_dues"] == str(purchase.grand_total)


def test_405_for_write_methods(api_client):
    """POST/PUT/PATCH/DELETE on the ledger endpoint return 405 in the
    standard error format."""
    company = make_company()
    key = uuid4()
    headers = {"HTTP_IDEMPOTENCY-KEY": str(key)}
    for method in ("post", "put", "patch", "delete"):
        response = getattr(api_client, method)(
            _ledger_url(company.id), {}, format="json", **headers
        )
        assert (
            response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        ), f"{method.upper()} ledger"
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"
