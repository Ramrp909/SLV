"""API tests for POST/GET /api/v1/purchases/returns/ - purchase returns (T-404).

Covers blueprint 6.9, 6.10 and 7.3 (purchase_returns): provisional valuation,
GST reversed in proportion, PR-series numbering, idempotency, validation and
stock rules through the HTTP endpoint.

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
from apps.purchasing.models import PurchaseItem, PurchaseReturn
from apps.purchasing.services import PurchaseService
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

RETURNS_URL = "/api/v1/purchase-returns/"
RATE_18 = Decimal("18")


def _billing_ready_product(**overrides):
    approve_gst_rate(RATE_18, label="test")
    defaults = {"gst_rate": RATE_18, "hsn_code": "3208"}
    defaults.update(overrides)
    return billing_ready_product(**defaults)


def _setup(product, purchase_quantity="10", purchase_unit_price="400"):
    """Create opening stock + a purchase, return (product, purchase_item)."""
    AppSettings.objects.filter(pk=1).update(state_code="29")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    purchase = PurchaseService.create_purchase(
        company=product.company,
        supplier_invoice_no="SI-API-RET",
        supplier_state="29",
        purchase_date=date(2026, 11, 5),
        notes="",
        items=[
            {
                "product_id": product.id,
                "quantity": Decimal(purchase_quantity),
                "unit_price": Decimal(purchase_unit_price),
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
        request=None,
        idempotency_key="11111111-1111-1111-1111-111111111111",
    )
    purchase_item = PurchaseItem.objects.get(purchase=purchase)
    return product, purchase_item


def _valid_body(product, purchase_item):
    return {
        "company": product.company_id,
        "return_date": "2026-11-06",
        "reason": "",
        "items": [
            {
                "product_id": product.id,
                "quantity": "5",
                "purchase_item_id": purchase_item.id,
            }
        ],
    }


def _post(client, body, key):
    return client.post(RETURNS_URL, body, format="json", **{"HTTP_IDEMPOTENCY-KEY": key})


def test_401_without_authentication():
    response = APIClient().post(RETURNS_URL, {}, format="json")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_405_for_other_methods(api_client):
    for method in ("put", "patch", "delete"):
        response = getattr(api_client, method)(RETURNS_URL)
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def test_missing_idempotency_key(api_client):
    product = _billing_ready_product(product_code="API-RET-3")
    _, purchase_item = _setup(product)
    response = api_client.post(RETURNS_URL, _valid_body(product, purchase_item), format="json")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_invalid_idempotency_key(api_client):
    product = _billing_ready_product(product_code="API-RET-4")
    _, purchase_item = _setup(product)
    response = _post(api_client, _valid_body(product, purchase_item), "not-a-uuid")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"


def test_success_201_body_shape(api_client):
    product = _billing_ready_product(product_code="API-RET-5")
    _, purchase_item = _setup(product)
    key = "22222222-2222-2222-2222-222222222222"
    response = _post(api_client, _valid_body(product, purchase_item), key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert data["return_no"].startswith("PR/261106/")
    assert data["company"] == product.company_id
    # Return 5 of 10 tins: taxable 2000, GST 360 (recoverable), total 2360.
    assert data["taxable_total"] == "2000.00"
    assert data["gst_total"] == "360.00"
    assert data["recoverable_gst_reversed"] == "360.00"
    assert data["non_recoverable_gst_reversed"] == "0.00"
    assert data["total"] == "2360.00"
    assert data["reason"] == ""

    items = data["items"]
    assert len(items) == 1
    item = items[0]
    assert item["product"] == product.id
    assert item["quantity"] == "5.000"
    assert item["taxable_value"] == "2000.00"
    assert item["gst_amount"] == "360.00"
    assert item["valuation_cost_per_unit"] == "400.0000"
    assert item["line_total"] == "2360.00"

    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("15.000")
    assert product.avg_buying_price == Decimal("333.3333")
    assert PurchaseReturn.objects.count() == 1
    assert (
        StockMovement.objects.filter(product=product, movement_type="PURCHASE_RETURN").count() == 1
    )
    assert AuditLog.objects.filter(action="purchase_return.created").count() == 1
    assert isinstance(data["total"], str)
    assert isinstance(item["line_total"], str)


def test_replay_returns_stored_response(api_client):
    product = _billing_ready_product(product_code="API-RET-6")
    _, purchase_item = _setup(product)
    key = "33333333-3333-3333-3333-333333333333"
    r1 = _post(api_client, _valid_body(product, purchase_item), key)
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, _valid_body(product, purchase_item), key)
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.get("Idempotent-Replayed") == "true"
    assert r2.json() == r1.json()
    assert PurchaseReturn.objects.count() == 1
    assert (
        StockMovement.objects.filter(product=product, movement_type="PURCHASE_RETURN").count() == 1
    )
    assert AuditLog.objects.filter(action="purchase_return.created").count() == 1


def test_same_key_different_body_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-7")
    _, purchase_item = _setup(product)
    key = "44444444-4444-4444-4444-444444444444"
    r1 = _post(api_client, _valid_body(product, purchase_item), key)
    assert r1.status_code == status.HTTP_201_CREATED
    body2 = dict(_valid_body(product, purchase_item))
    body2["items"][0]["quantity"] = "8"
    r2 = _post(api_client, body2, key)
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert PurchaseReturn.objects.count() == 1


def test_unknown_company_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-8")
    _, purchase_item = _setup(product)
    body = _valid_body(product, purchase_item)
    body["company"] = 999999
    key = "55555555-5555-5555-5555-555555555555"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "company" in response.json()["fields"]
    assert PurchaseReturn.objects.count() == 0


def test_unknown_product_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-9")
    _, purchase_item = _setup(product)
    body = _valid_body(product, purchase_item)
    body["items"][0]["product_id"] = 999999
    key = "66666666-6666-6666-6666-666666666666"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert PurchaseReturn.objects.count() == 0


def test_product_not_billing_ready_rejected(api_client):
    nb = Product.objects.create(
        product_code="API-RET-NB",
        company=make_company(),
        product_type="NoTax",
        pack_size=Decimal("1"),
        pack_unit="PCS",
    )
    # Not billing-ready: no GST rate / HSN. A return must still be rejected.
    give_opening_stock(nb, Decimal("2"), Decimal("100"), date(2026, 11, 1))
    body = {
        "company": nb.company_id,
        "return_date": "2026-11-06",
        "reason": "",
        "items": [
            {
                "product_id": nb.id,
                "quantity": "2",
                "purchase_item_id": None,
                "unit_price": "100",
            }
        ],
    }
    key = "77777777-7777-7777-7777-777777777777"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "PRODUCT_NOT_BILLING_READY"
    assert PurchaseReturn.objects.count() == 0


def test_quantity_json_number_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-10")
    _, purchase_item = _setup(product)
    body = _valid_body(product, purchase_item)
    body["items"][0]["quantity"] = 5
    key = "88888888-8888-8888-8888-888888888888"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "JSON string" in response.json()["fields"]["items"]
    assert PurchaseReturn.objects.count() == 0


def test_get_purchase_return_detail(api_client):
    product = _billing_ready_product(product_code="API-RET-11")
    _, purchase_item = _setup(product)
    key = "99999999-9999-9999-9999-999999999999"
    post_response = _post(api_client, _valid_body(product, purchase_item), key)
    assert post_response.status_code == status.HTTP_201_CREATED
    return_id = post_response.json()["id"]

    response = api_client.get(f"/api/v1/purchase-returns/{return_id}/")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["id"] == return_id
    assert data["return_no"].startswith("PR/261106/")
    assert len(data["items"]) == 1
    assert data["items"][0]["product"] == product.id

    response_404 = api_client.get("/api/v1/purchase-returns/999999/")
    assert response_404.status_code == status.HTTP_404_NOT_FOUND
    assert response_404.json()["code"] == "NOT_FOUND"


def test_list_purchase_returns_paginated(api_client):
    company = make_company()
    product = _billing_ready_product(product_code="API-RET-12", company=company)
    _, purchase_item = _setup(product)
    key = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    _post(api_client, _valid_body(product, purchase_item), key)

    response = api_client.get(RETURNS_URL)
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert "results" in data
    assert data["count"] >= 1

    response_company = api_client.get(RETURNS_URL, {"company": company.id})
    assert response_company.status_code == status.HTTP_200_OK
    assert response_company.json()["count"] >= 1


def test_no_return_or_audit_after_rejected_request(api_client):
    product = _billing_ready_product(product_code="API-RET-13")
    _, purchase_item = _setup(product)
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="purchase_return.created").count()
    body = _valid_body(product, purchase_item)
    body["items"][0]["quantity"] = "abc"
    key = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    _post(api_client, body, key)
    assert PurchaseReturn.objects.count() == 0
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="purchase_return.created").count() == audits_before


def test_return_exceeds_purchased_quantity_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-14")
    AppSettings.objects.filter(pk=1).update(state_code="29")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))
    purchase = PurchaseService.create_purchase(
        company=product.company,
        supplier_invoice_no="SI-API-RET-14",
        supplier_state="29",
        purchase_date=date(2026, 11, 5),
        notes="",
        items=[
            {
                "product_id": product.id,
                "quantity": Decimal("1"),
                "unit_price": Decimal("100"),
                "gst_rate": RATE_18,
                "itc_eligible": True,
            }
        ],
        request=None,
        idempotency_key="cccccccc-cccc-cccc-cccc-cccccccccccc",
    )
    purchase_item = PurchaseItem.objects.get(purchase=purchase)
    body = _valid_body(product, purchase_item)
    body["items"][0]["quantity"] = "5"
    key = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == 0


def test_non_referenced_return_success(api_client):
    product = _billing_ready_product(product_code="API-RET-NREF")
    give_opening_stock(product, Decimal("10"), Decimal("300"), date(2026, 11, 1))
    body = {
        "company": product.company_id,
        "return_date": "2026-11-06",
        "reason": "",
        "items": [
            {
                "product_id": product.id,
                "quantity": "5",
                "purchase_item_id": None,
                "unit_price": "400",
                "gst_rate": "18",
                "itc_eligible": True,
            }
        ],
    }
    key = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert data["total"] == "2360.00"
    assert data["recoverable_gst_reversed"] == "360.00"
    item = data["items"][0]
    assert item["valuation_cost_per_unit"] == "300.0000"
    assert item["line_total"] == "2360.00"
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("5.000")
    assert PurchaseReturn.objects.count() == 1


def test_gst_rate_json_number_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-GST")
    _, purchase_item = _setup(product)
    body = _valid_body(product, purchase_item)
    body["items"][0]["gst_rate"] = 18  # JSON number, not a string
    key = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == 0


def test_line_total_overflow_rejected(api_client):
    product = _billing_ready_product(product_code="API-RET-OVF")
    give_opening_stock(product, Decimal("2"), Decimal("300"), date(2026, 11, 1))
    body = {
        "company": product.company_id,
        "return_date": "2026-11-06",
        "reason": "",
        "items": [
            {
                "product_id": product.id,
                "quantity": "9999999",
                "purchase_item_id": None,
                "unit_price": "9999999999.99",
                "gst_rate": "18",
                "itc_eligible": True,
            }
        ],
    }
    key = "11111111-1111-1111-1111-111111111111"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert PurchaseReturn.objects.count() == 0
