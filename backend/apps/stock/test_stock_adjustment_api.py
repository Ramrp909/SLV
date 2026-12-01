"""API tests for POST /api/v1/stock/adjustments/ - idempotency, validation, stock rules."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import ensure_seed_data, give_opening_stock, make_product

from apps.core.models import AuditLog
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

ADJUST_URL = "/api/v1/stock/adjustments/"


def _today_kolkata():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def _valid_body(product):
    return {"product": product.id, "direction": "OUT", "quantity": "3", "reason_code": "DAMAGE"}


def _post(client, body, key):
    return client.post(ADJUST_URL, body, format="json", **{"HTTP_IDEMPOTENCY-KEY": key})


def test_401_without_authentication():
    client = APIClient()
    response = client.post(ADJUST_URL, {}, format="json")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_405_for_other_methods(api_client):
    for method in ("get", "put", "patch", "delete"):
        response = getattr(api_client, method)(ADJUST_URL)
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def test_missing_idempotency_key(api_client):
    product = make_product(product_code="ADJ-1")
    response = api_client.post(ADJUST_URL, _valid_body(product), format="json")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_invalid_idempotency_key(api_client):
    product = make_product(product_code="ADJ-2")
    response = _post(api_client, _valid_body(product), "not-a-uuid")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"


def test_success_201_body_shape(api_client):
    ensure_seed_data()
    product = make_product(product_code="ADJ-3")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    key = "11111111-1111-1111-1111-111111111111"
    body = _valid_body(product)
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert set(data.keys()) == {"movement", "product"}
    movement = data["movement"]
    assert movement["id"] is not None
    assert movement["product"] == product.id
    assert movement["product_code"] == product.product_code
    assert movement["movement_type"] == "ADJ_OUT"
    assert movement["quantity"] == "-3.000"
    assert movement["qty_after"] == "7.000"
    assert movement["unit_cost"] == "100.0000"
    assert movement["avg_cost_after"] == "100.0000"
    assert movement["reference_type"] == "adjustment"
    assert movement["reference_id"] == str(product.id)
    assert movement["reason"] == "DAMAGE"
    assert movement["movement_date"] == _today_kolkata().isoformat()
    assert isinstance(movement["quantity"], str)
    assert isinstance(movement["qty_after"], str)
    product_snapshot = data["product"]
    assert product_snapshot["id"] == product.id
    assert product_snapshot["product_code"] == product.product_code
    assert product_snapshot["qty_on_hand"] == "7.000"
    assert product_snapshot["avg_buying_price"] == "100.0000"
    assert product_snapshot["last_buying_price"] is None
    assert isinstance(product_snapshot["qty_on_hand"], str)
    assert StockMovement.objects.filter(product=product, movement_type="ADJ_OUT").count() == 1
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == 1


def test_default_movement_date_is_today(api_client):
    product = make_product(product_code="ADJ-4")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    key = "44444444-4444-4444-4444-444444444444"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["movement"]["movement_date"] == _today_kolkata().isoformat()


def test_future_date_rejected(api_client):
    product = make_product(product_code="ADJ-5")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    body = _valid_body(product)
    body["movement_date"] = (_today_kolkata() + timedelta(days=1)).isoformat()
    key = "55555555-5555-5555-5555-555555555555"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "FUTURE_DATE_NOT_ALLOWED"
    assert "movement_date" in response.json()["fields"]


def test_backdated_adjustment_accepted(api_client):
    product = make_product(product_code="ADJ-6")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    body = _valid_body(product)
    body["movement_date"] = "2026-01-01"
    key = "66666666-6666-6666-6666-666666666666"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["movement"]["movement_date"] == "2026-01-01"


def test_replay_returns_stored_response(api_client):
    product = make_product(product_code="ADJ-7")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    body = _valid_body(product)
    key = "77777777-7777-7777-7777-777777777777"
    r1 = _post(api_client, body, key)
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, body, key)
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.get("Idempotent-Replayed") == "true"
    assert r2.json() == r1.json()
    assert StockMovement.objects.filter(product=product, movement_type="ADJ_OUT").count() == 1
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == 1


def test_same_key_different_body_rejected(api_client):
    product = make_product(product_code="ADJ-8")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    key = "88888888-8888-8888-8888-888888888888"
    r1 = _post(api_client, _valid_body(product), key)
    assert r1.status_code == status.HTTP_201_CREATED
    body2 = dict(_valid_body(product), quantity="6")
    r2 = _post(api_client, body2, key)
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert StockMovement.objects.filter(product=product, movement_type="ADJ_OUT").count() == 1


@pytest.mark.parametrize("bad_qty", ["abc", "0", "-1", "1.0001"])
def test_quantity_invalid(api_client, bad_qty):
    product = make_product(product_code="ADJ-9")
    body = _valid_body(product)
    body["quantity"] = bad_qty
    key = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "quantity" in response.json()["fields"]


def test_quantity_json_number_rejected(api_client):
    product = make_product(product_code="ADJ-10")
    body = _valid_body(product)
    body["quantity"] = 10
    key = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "quantity" in response.json()["fields"]


def test_fractional_quantity_rejected_for_non_fractional_product(api_client):
    product = make_product(product_code="ADJ-11", allow_fractional_qty=False)
    body = _valid_body(product)
    body["quantity"] = "1.5"
    key = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "quantity" in response.json()["fields"]


@pytest.mark.parametrize("bad_cost", ["-1", "1.00001"])
def test_unit_cost_invalid(api_client, bad_cost):
    product = make_product(product_code="ADJ-12")
    body = {
        "product": product.id,
        "direction": "IN",
        "quantity": "5",
        "reason_code": "FOUND",
        "unit_cost": bad_cost,
    }
    key = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "unit_cost" in response.json()["fields"]


def test_unit_cost_json_number_rejected(api_client):
    product = make_product(product_code="ADJ-13")
    body = {
        "product": product.id,
        "direction": "IN",
        "quantity": "5",
        "reason_code": "FOUND",
        "unit_cost": 50,
    }
    key = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "unit_cost" in response.json()["fields"]


def test_unit_cost_on_out_rejected(api_client):
    product = make_product(product_code="ADJ-14")
    body = dict(_valid_body(product), unit_cost="50")
    key = "10101010-1010-1010-1010-101010101010"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "unit_cost" in response.json()["fields"]


def test_wrong_reason_for_direction(api_client):
    product = make_product(product_code="ADJ-15")
    body = {"product": product.id, "direction": "IN", "quantity": "3", "reason_code": "DAMAGE"}
    key = "20202020-2020-2020-2020-202020202020"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "reason_code" in response.json()["fields"]


def test_other_without_note_rejected(api_client):
    product = make_product(product_code="ADJ-16")
    body = {"product": product.id, "direction": "IN", "quantity": "3", "reason_code": "OTHER"}
    key = "30303030-3030-3030-3030-303030303030"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "note" in response.json()["fields"]


def test_note_over_300_rejected(api_client):
    product = make_product(product_code="ADJ-17")
    body = {
        "product": product.id,
        "direction": "IN",
        "quantity": "3",
        "reason_code": "OTHER",
        "note": "x" * 300,
    }
    key = "40404040-4040-4040-4040-404040404040"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "note" in response.json()["fields"]


def test_reason_text_includes_note(api_client):
    product = make_product(product_code="ADJ-18")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    body = {
        "product": product.id,
        "direction": "IN",
        "quantity": "2",
        "reason_code": "FOUND",
        "note": "open box",
    }
    key = "50505050-5050-5050-5050-505050505050"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json()["movement"]["reason"] == "FOUND: open box"


def test_insufficient_stock_409_nothing_written(api_client):
    product = make_product(product_code="ADJ-19")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()
    body = dict(_valid_body(product), quantity="10")
    key = "60606060-6060-6060-6060-606060606060"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "INSUFFICIENT_STOCK"
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before


def test_stock_not_tracked_409(api_client):
    product = make_product(product_code="ADJ-20", track_stock=False)
    key = "70707070-7070-7070-7070-707070707070"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "STOCK_NOT_TRACKED"


def test_unknown_product(api_client):
    body = {"product": 999999, "direction": "OUT", "quantity": "3", "reason_code": "DAMAGE"}
    key = "80808080-8080-8080-8080-808080808080"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "product" in response.json()["fields"]


def test_product_without_price_gst_hsn_works(api_client):
    product = make_product(product_code="ADJ-21")  # no price, GST, HSN
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    key = "90909090-9090-9090-9090-909090909090"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED, response.content


def test_products_api_shows_quantity_after_adjustment(api_client):
    product = make_product(product_code="ADJ-22")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    key = "a0a0a0a0-a0a0-a0a0-a0a0-a0a0a0a0a0a0"
    _post(api_client, _valid_body(product), key)
    response = api_client.get(f"/api/v1/products/{product.id}/")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["qty_on_hand"] == "7.000"


def test_no_movement_or_audit_after_rejected_request(api_client):
    product = make_product(product_code="ADJ-23")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()
    body = _valid_body(product)
    body["quantity"] = "abc"
    key = "b0b0b0b0-b0b0-b0b0-b0b0-b0b0b0b0b0b0"
    _post(api_client, body, key)
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before


@pytest.mark.parametrize(
    "bad_qty", ["NaN", "Infinity", "-Infinity", "1e3", "1E-5", "+5", "٣", "10000000"]
)
def test_adjustment_quantity_hardening_rejected(api_client, bad_qty):
    product = make_product(product_code="ADJ-J-1")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()
    body = _valid_body(product)
    body["quantity"] = bad_qty
    key = "c3333333-c333-c333-c333-c33333333333"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "quantity" in response.json()["fields"]
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before


@pytest.mark.parametrize(
    "bad_cost", ["NaN", "Infinity", "-Infinity", "1e3", "1E-5", "+5", "٣", "10000000000"]
)
def test_adjustment_unit_cost_hardening_rejected(api_client, bad_cost):
    product = make_product(product_code="ADJ-J-2")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()
    body = {
        "product": product.id,
        "direction": "IN",
        "quantity": "5",
        "reason_code": "FOUND",
        "unit_cost": bad_cost,
    }
    key = "c4444444-c444-c444-c444-c44444444444"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "unit_cost" in response.json()["fields"]
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before
