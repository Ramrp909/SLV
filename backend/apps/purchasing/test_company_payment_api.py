"""API tests for POST /api/v1/companies/{id}/payments/ — idempotency, dues, split.

GST rates (18) and amounts are illustrative test data only.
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
from apps.purchasing.models import CompanyPayment, Purchase
from apps.purchasing.services import PurchaseService

pytestmark = pytest.mark.api

PAYMENTS_URL_TEMPLATE = "/api/v1/companies/{}/payments/"

RATE_18 = Decimal("18")
PURCHASE_DATE = date(2026, 11, 5)
PAYMENT_DATE = date(2026, 11, 10)


def _billing_ready_product(**overrides):
    approve_gst_rate(Decimal("18"), label="test")
    defaults = {"gst_rate": Decimal("18"), "hsn_code": "3208"}
    defaults.update(overrides)
    return billing_ready_product(**defaults)


def _create_purchase_via_service(company, product, key):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    return PurchaseService.create_purchase(
        company=company,
        supplier_invoice_no="SI-API-PAY-1",
        supplier_state="29",
        purchase_date=PURCHASE_DATE,
        notes="",
        items=[
            {
                "product_id": product.id,
                "quantity": Decimal("10"),
                "unit_price": Decimal("400"),
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
        request=None,
        idempotency_key=key,
    )


def _payments_url(company_id):
    return PAYMENTS_URL_TEMPLATE.format(company_id)


def _post(client, url, body, key):
    return client.post(url, body, format="json", **{"HTTP_IDEMPOTENCY-KEY": key})


def test_401_without_authentication():
    response = APIClient().post(_payments_url(1), {}, format="json")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_missing_idempotency_key(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-1", company=company)
    _create_purchase_via_service(company, product, uuid4())
    response = api_client.post(_payments_url(company.id), {"amount": "1000"}, format="json")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_invalid_idempotency_key(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-2", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "not-a-uuid"
    response = _post(
        api_client,
        _payments_url(company.id),
        {"amount": "1000", "payment_date": "2026-11-10", "mode": "BANK"},
        key,
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"


def test_success_201_full_payment(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-3", company=company)
    purchase = _create_purchase_via_service(company, product, uuid4())
    key = "11111111-1111-1111-1111-111111111111"
    body = {
        "amount": str(purchase.grand_total),
        "payment_date": "2026-11-10",
        "mode": "BANK",
        "reference": "BANK-REF-1",
        "note": "Full payment",
    }
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["amount"] == str(purchase.grand_total)
    assert data[0]["purchase"] == purchase.id
    assert data[0]["mode"] == "BANK"
    assert data[0]["reference"] == "BANK-REF-1"
    assert data[0]["note"] == "Full payment"
    assert isinstance(data[0]["amount"], str)

    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.PAID
    assert purchase.paid_amount == purchase.grand_total
    assert CompanyPayment.objects.count() == 1


def test_success_201_partial_payment(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-4", company=company)
    purchase = _create_purchase_via_service(company, product, uuid4())
    key = "22222222-2222-2222-2222-222222222222"
    half = str(purchase.grand_total / 2)
    body = {"amount": half, "payment_date": "2026-11-10", "mode": "UPI"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert len(data) == 1
    assert data[0]["amount"] == half

    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.PARTIAL
    assert purchase.paid_amount == Decimal(half)


def test_split_across_multiple_purchases(api_client):
    company = make_company()
    p1 = _billing_ready_product(product_code="API-PAY-5a", company=company)
    p2 = _billing_ready_product(product_code="API-PAY-5b", company=company)
    pur1 = _create_purchase_via_service(company, p1, uuid4())
    pur2 = _create_purchase_via_service(company, p2, uuid4())

    key = "33333333-3333-3333-3333-333333333333"
    # Pay enough to cover pur1 fully and part of pur2.
    amount = str(pur1.grand_total + pur2.grand_total / 2)
    body = {"amount": amount, "payment_date": "2026-11-10", "mode": "CASH"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert len(data) == 2

    # First allocation goes to pur1 (oldest).
    alloc_by_purchase = {d["purchase"]: d["amount"] for d in data}
    assert alloc_by_purchase[pur1.id] == str(pur1.grand_total)
    assert alloc_by_purchase[pur2.id] == str(pur2.grand_total / 2)

    pur1.refresh_from_db()
    pur2.refresh_from_db()
    assert pur1.payment_status == Purchase.PaymentStatus.PAID
    assert pur2.payment_status == Purchase.PaymentStatus.PARTIAL


def test_payment_exceeds_dues_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-6", company=company)
    purchase = _create_purchase_via_service(company, product, uuid4())
    key = "44444444-4444-4444-4444-444444444444"
    body = {
        "amount": str(purchase.grand_total + Decimal("100")),
        "payment_date": "2026-11-10",
        "mode": "BANK",
    }
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "PAYMENT_EXCEEDS_DUE"
    purchase.refresh_from_db()
    assert purchase.payment_status == Purchase.PaymentStatus.UNPAID
    assert CompanyPayment.objects.count() == 0


def test_replay_returns_stored_response(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-7", company=company)
    purchase = _create_purchase_via_service(company, product, uuid4())
    key = "55555555-5555-5555-5555-555555555555"
    body = {
        "amount": str(purchase.grand_total),
        "payment_date": "2026-11-10",
        "mode": "BANK",
    }
    r1 = _post(api_client, _payments_url(company.id), body, key)
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, _payments_url(company.id), body, key)
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.get("Idempotent-Replayed") == "true"
    assert r2.json() == r1.json()
    assert CompanyPayment.objects.count() == 1


def test_same_key_different_body_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-8", company=company)
    purchase = _create_purchase_via_service(company, product, uuid4())
    key = "66666666-6666-6666-6666-666666666666"
    body = {
        "amount": str(purchase.grand_total),
        "payment_date": "2026-11-10",
        "mode": "BANK",
    }
    r1 = _post(api_client, _payments_url(company.id), body, key)
    assert r1.status_code == status.HTTP_201_CREATED
    body2 = dict(body)
    body2["amount"] = str(purchase.grand_total / 2)
    r2 = _post(api_client, _payments_url(company.id), body2, key)
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert CompanyPayment.objects.count() == 1


def test_unknown_company_404(api_client):
    key = "77777777-7777-7777-7777-777777777777"
    body = {"amount": "1000", "payment_date": "2026-11-10", "mode": "BANK"}
    response = _post(api_client, _payments_url(999999), body, key)
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_amount_must_be_string(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-9", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "88888888-8888-8888-8888-888888888888"
    body = {
        "amount": 1000,
        "payment_date": "2026-11-10",
        "mode": "BANK",
    }
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_405_for_other_methods(api_client):
    company = make_company()
    key = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    for method in ("get", "put", "patch", "delete"):
        response = getattr(api_client, method)(
            _payments_url(company.id), **{"HTTP_IDEMPOTENCY-KEY": key}
        )
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def test_inactive_company_api_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-10", company=company)
    _create_purchase_via_service(company, product, uuid4())
    # Deactivate the company after the purchase exists.
    company.is_active = False
    company.save(update_fields=["is_active", "updated_at"])
    key = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    body = {"amount": "1000", "payment_date": "2026-11-10", "mode": "BANK"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_zero_amount_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-11", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    body = {"amount": "0", "payment_date": "2026-11-10", "mode": "BANK"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_negative_amount_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-12", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    body = {"amount": "-50", "payment_date": "2026-11-10", "mode": "BANK"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_oversized_amount_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-13", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    body = {"amount": "10000000000.00", "payment_date": "2026-11-10", "mode": "BANK"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_oversized_reference_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-14", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    body = {
        "amount": "1000",
        "payment_date": "2026-11-10",
        "mode": "BANK",
        "reference": "x" * 101,
    }
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0


def test_invalid_mode_rejected(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PAY-15", company=company)
    _create_purchase_via_service(company, product, uuid4())
    key = "11111111-1111-1111-1111-111111111111"
    body = {"amount": "1000", "payment_date": "2026-11-10", "mode": "BITCOIN"}
    response = _post(api_client, _payments_url(company.id), body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert CompanyPayment.objects.count() == 0
