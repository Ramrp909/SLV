"""API tests for POST/GET /api/v1/purchases/ - idempotency, validation, stock.

GST rates (5, 12, 18) and amounts are illustrative test data only.
"""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import (
    approve_gst_rate,
    billing_ready_product,
    give_opening_stock,
    make_company,
)

from apps.catalog.models import Product
from apps.core.models import AppSettings, AuditLog
from apps.purchasing.models import Purchase
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

PURCHASES_URL = "/api/v1/purchases/"


def _billing_ready_product(**overrides):
    approve_gst_rate(Decimal("18"), label="test")
    defaults = {"gst_rate": Decimal("18"), "hsn_code": "3208"}
    defaults.update(overrides)
    return billing_ready_product(**defaults)


def _valid_body(product):
    return {
        "company": product.company_id,
        "supplier_invoice_no": "SI-API-1",
        "supplier_state": "29",
        "purchase_date": "2026-11-05",
        "notes": "",
        "items": [
            {
                "product_id": product.id,
                "quantity": "10",
                "unit_price": "400",
                "gst_rate": "18",
                "itc_eligible": True,
            }
        ],
    }


def _post(client, body, key):
    return client.post(PURCHASES_URL, body, format="json", **{"HTTP_IDEMPOTENCY-KEY": key})


def test_401_without_authentication():
    # Authentication is checked before any database access, so no product is
    # needed and the test keeps no DB access (api marker only).
    response = APIClient().post(PURCHASES_URL, {}, format="json")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_405_for_other_methods(api_client):
    for method in ("put", "patch", "delete"):
        response = getattr(api_client, method)(PURCHASES_URL)
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def test_missing_idempotency_key(api_client):
    product = _billing_ready_product(product_code="API-PU-3")
    response = api_client.post(PURCHASES_URL, _valid_body(product), format="json")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_invalid_idempotency_key(api_client):
    product = _billing_ready_product(product_code="API-PU-4")
    response = _post(api_client, _valid_body(product), "not-a-uuid")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"


def test_success_201_body_shape(api_client):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = _billing_ready_product(product_code="API-PU-5")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    key = "11111111-1111-1111-1111-111111111111"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert data["purchase_no"].startswith("PUR/261105/")
    assert data["company"] == product.company_id
    assert data["grand_total"] == "4720.00"
    assert data["taxable_total"] == "4000.00"
    assert data["gst_total"] == "720.00"
    assert data["recoverable_gst_total"] == "720.00"
    assert data["non_recoverable_gst_total"] == "0.00"
    assert data["cgst_total"] == "360.00"
    assert data["sgst_total"] == "360.00"
    assert data["igst_total"] == "0.00"
    assert data["payment_status"] == "UNPAID"
    assert data["paid_amount"] == "0.00"

    items = data["items"]
    assert len(items) == 1
    item = items[0]
    assert item["product"] == product.id
    assert item["quantity"] == "10.000"
    assert item["unit_price"] == "400.00"
    assert item["inventory_cost_per_unit"] == "400.0000"
    assert item["avg_before"] == "300.0000"
    assert item["avg_after"] == "350.0000"
    assert item["cgst"] == "360.00"
    assert item["sgst"] == "360.00"

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("20.000")
    assert product.avg_buying_price == Decimal("350.0000")
    assert Purchase.objects.count() == 1
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1
    assert AuditLog.objects.filter(action="purchase.created").count() == 1
    assert isinstance(data["grand_total"], str)
    assert isinstance(item["line_total"], str)


def test_replay_returns_stored_response(api_client):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = _billing_ready_product(product_code="API-PU-6")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))
    key = "22222222-2222-2222-2222-222222222222"
    r1 = _post(api_client, _valid_body(product), key)
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, _valid_body(product), key)
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.get("Idempotent-Replayed") == "true"
    assert r2.json() == r1.json()
    assert Purchase.objects.count() == 1
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1
    assert AuditLog.objects.filter(action="purchase.created").count() == 1


def test_same_key_different_body_rejected(api_client):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = _billing_ready_product(product_code="API-PU-7")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))
    key = "33333333-3333-3333-3333-333333333333"
    r1 = _post(api_client, _valid_body(product), key)
    assert r1.status_code == status.HTTP_201_CREATED
    body2 = dict(_valid_body(product))
    body2["items"][0]["quantity"] = "20"
    r2 = _post(api_client, body2, key)
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert Purchase.objects.count() == 1
    assert StockMovement.objects.filter(product=product, movement_type="PURCHASE").count() == 1


def test_unknown_company_rejected(api_client):
    product = _billing_ready_product(product_code="API-PU-8")
    body = _valid_body(product)
    body["company"] = 999999
    key = "44444444-4444-4444-4444-444444444444"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "company" in response.json()["fields"]
    assert Purchase.objects.count() == 0


def test_unknown_product_rejected(api_client):
    product = _billing_ready_product(product_code="API-PU-9")
    body = _valid_body(product)
    body["items"][0]["product_id"] = 999999
    key = "55555555-5555-5555-5555-555555555555"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert Purchase.objects.count() == 0


def test_product_not_billing_ready_rejected(api_client):
    nb = Product.objects.create(
        product_code="API-PU-NB",
        company=make_company(),
        product_type="NoTax",
        pack_size=Decimal("1"),
        pack_unit="PCS",
    )
    body = _valid_body(nb)
    key = "66666666-6666-6666-6666-666666666666"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "PRODUCT_NOT_BILLING_READY"
    assert Purchase.objects.count() == 0


def test_quantity_json_number_rejected(api_client):
    product = _billing_ready_product(product_code="API-PU-10")
    body = _valid_body(product)
    body["items"][0]["quantity"] = 10
    key = "77777777-7777-7777-7777-777777777777"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "JSON string" in response.json()["fields"]["items"]
    assert Purchase.objects.count() == 0


def test_get_purchase_detail(api_client):
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = _billing_ready_product(product_code="API-PU-11")
    give_opening_stock(product, Decimal("4"), Decimal("100"), date(2026, 11, 1))
    key = "88888888-8888-8888-8888-888888888888"
    post_response = _post(api_client, _valid_body(product), key)
    assert post_response.status_code == status.HTTP_201_CREATED
    purchase_id = post_response.json()["id"]

    response = api_client.get(f"/api/v1/purchases/{purchase_id}/")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["id"] == purchase_id
    assert data["purchase_no"].startswith("PUR/261105/")
    assert len(data["items"]) == 1
    assert data["items"][0]["product"] == product.id

    response_404 = api_client.get("/api/v1/purchases/999999/")
    assert response_404.status_code == status.HTTP_404_NOT_FOUND
    assert response_404.json()["code"] == "NOT_FOUND"


def test_list_purchases_paginated(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-PU-12", company=company)
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 11, 1))
    key = "99999999-9999-9999-9999-999999999999"
    _post(api_client, _valid_body(product), key)

    response = api_client.get(PURCHASES_URL)
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert "results" in data
    assert data["count"] >= 1

    response_company = api_client.get(PURCHASES_URL, {"company": company.id})
    assert response_company.status_code == status.HTTP_200_OK
    assert response_company.json()["count"] >= 1


def test_no_purchase_or_audit_after_rejected_request(api_client):
    product = _billing_ready_product(product_code="API-PU-13")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase.created").count()
    body = _valid_body(product)
    body["items"][0]["quantity"] = "abc"
    key = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    _post(api_client, body, key)
    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase.created").count() == audits_before


def test_zero_gst_rate_purchase_api(api_client):
    approve_gst_rate(Decimal("0.00"), label="test")
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = Product.objects.create(
        product_code="API-PU-ZERO",
        company=make_company(),
        product_type="Nil",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=Decimal("10.00"),
        gst_rate=Decimal("0.00"),
        hsn_code="3208",
    )
    give_opening_stock(product, Decimal("5"), Decimal("200"), date(2026, 11, 1))
    body = _valid_body(product)
    body["items"][0]["quantity"] = "5"
    body["items"][0]["unit_price"] = "200"
    body["items"][0]["gst_rate"] = "0.00"
    key = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert data["gst_total"] == "0.00"
    assert data["cgst_total"] == "0.00"
    assert data["sgst_total"] == "0.00"
    assert data["igst_total"] == "0.00"
    assert data["grand_total"] == "1000.00"
    item = data["items"][0]
    assert item["cgst"] == "0.00"
    assert item["sgst"] == "0.00"
    assert item["igst"] == "0.00"
    assert item["line_total"] == "1000.00"
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("10.000")
    assert product.avg_buying_price == Decimal("200.0000")


def test_product_without_selling_price_purchasable_api(api_client):
    approve_gst_rate(Decimal("18"), label="test")
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = Product.objects.create(
        product_code="API-PU-NOSP",
        company=make_company(),
        product_type="NoPrice",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=None,
        gst_rate=Decimal("18"),
        hsn_code="3208",
    )
    give_opening_stock(product, Decimal("3"), Decimal("100"), date(2026, 11, 1))
    body = _valid_body(product)
    key = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json()["grand_total"] == "4720.00"


def test_stock_service_failure_rolls_back(api_client):
    approve_gst_rate(Decimal("18"), label="test")
    AppSettings.objects.filter(pk=1).update(state_code="29")
    product = Product.objects.create(
        product_code="API-PU-NT",
        company=make_company(),
        product_type="NoTrack",
        pack_size=Decimal("1"),
        pack_unit="PCS",
        selling_price=Decimal("10.00"),
        gst_rate=Decimal("18"),
        hsn_code="3208",
        track_stock=False,
    )
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase.created").count()
    body = _valid_body(product)
    key = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "STOCK_NOT_TRACKED"
    assert Purchase.objects.count() == 0
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase.created").count() == audits_before


def test_supplier_fields_too_long_rejected(api_client):
    product = _billing_ready_product(product_code="API-PU-LONG")
    key = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    body = _valid_body(product)
    body["supplier_invoice_no"] = "x" * 101
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"]["supplier_invoice_no"]
    assert Purchase.objects.count() == 0

    body = _valid_body(product)
    body["supplier_state"] = "y" * 101
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"]["supplier_state"]
    assert Purchase.objects.count() == 0


def test_unit_price_overflow_rejected(api_client):
    product = _billing_ready_product(product_code="API-PU-OVF")
    key = "10101010-1010-1010-1010-101010101010"
    body = _valid_body(product)
    # 11 integer digits -> exceeds Decimal(12, 2) money capacity.
    body["items"][0]["unit_price"] = "10000000000.00"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert Purchase.objects.count() == 0
    assert StockMovement.objects.filter(product=product).count() == 0
