"""API tests for POST /api/v1/stock/opening/ - idempotency, validation, stock rules."""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import ensure_seed_data, make_product

from apps.core.models import AuditLog
from apps.stock.models import StockMovement

pytestmark = pytest.mark.api

OPENING_URL = "/api/v1/stock/opening/"
KOLKATA_TODAY = date(2026, 11, 30)  # deterministic "today" for the test date


def _today_kolkata():
    from datetime import datetime

    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def _valid_body(product):
    return {"product": product.id, "quantity": "10", "unit_cost": "100"}


def _post(client, body, key):
    return client.post(OPENING_URL, body, format="json", **{"HTTP_IDEMPOTENCY-KEY": key})


def test_401_without_authentication():
    client = APIClient()
    response = client.post(OPENING_URL, {}, format="json")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_405_for_other_methods(api_client):
    for method in ("get", "put", "patch", "delete"):
        response = getattr(api_client, method)(OPENING_URL)
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def test_missing_idempotency_key(api_client):
    product = make_product(product_code="API-1")
    response = api_client.post(OPENING_URL, _valid_body(product), format="json")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_invalid_idempotency_key(api_client):
    product = make_product(product_code="API-2")
    response = _post(api_client, _valid_body(product), "not-a-uuid")
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"


def test_success_201_body_shape(api_client):
    ensure_seed_data()
    product = make_product(product_code="API-3")
    key = "11111111-1111-1111-1111-111111111111"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED, response.content
    data = response.json()
    assert set(data.keys()) == {"movement", "product"}
    movement = data["movement"]
    assert movement["id"] is not None
    assert movement["product"] == product.id
    assert movement["product_code"] == "API-3"
    assert movement["movement_type"] == "OPENING"
    assert movement["quantity"] == "10.000"
    assert movement["qty_after"] == "10.000"
    assert movement["unit_cost"] == "100.0000"
    assert movement["avg_cost_after"] == "100.0000"
    assert movement["reference_type"] == "opening"
    assert movement["reference_id"] == str(product.id)
    assert movement["reason"] == ""
    assert movement["movement_date"] == _today_kolkata().isoformat()
    assert isinstance(movement["quantity"], str)
    assert isinstance(movement["qty_after"], str)
    product_snapshot = data["product"]
    assert product_snapshot["id"] == product.id
    assert product_snapshot["product_code"] == "API-3"
    assert product_snapshot["qty_on_hand"] == "10.000"
    assert product_snapshot["avg_buying_price"] == "100.0000"
    assert product_snapshot["last_buying_price"] is None
    assert isinstance(product_snapshot["qty_on_hand"], str)
    assert StockMovement.objects.filter(product=product).count() == 1
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == 1


def test_default_movement_date_is_today(api_client):
    product = make_product(product_code="API-4")
    key = "44444444-4444-4444-4444-444444444444"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["movement"]["movement_date"] == _today_kolkata().isoformat()


def test_future_date_rejected(api_client):
    product = make_product(product_code="API-5")
    body = _valid_body(product)
    body["movement_date"] = (_today_kolkata() + timedelta(days=1)).isoformat()
    key = "55555555-5555-5555-5555-555555555555"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "FUTURE_DATE_NOT_ALLOWED"
    assert "movement_date" in response.json()["fields"]


def test_backdated_opening_accepted(api_client):
    product = make_product(product_code="API-6")
    body = _valid_body(product)
    body["movement_date"] = "2026-01-01"
    key = "66666666-6666-6666-6666-666666666666"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["movement"]["movement_date"] == "2026-01-01"


def test_replay_returns_stored_response(api_client):
    product = make_product(product_code="API-7")
    body = _valid_body(product)
    key = "77777777-7777-7777-7777-777777777777"
    r1 = _post(api_client, body, key)
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, body, key)
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.get("Idempotent-Replayed") == "true"
    assert r2.json() == r1.json()
    assert StockMovement.objects.filter(product=product).count() == 1
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == 1


def test_same_key_different_body_rejected(api_client):
    product = make_product(product_code="API-8")
    key = "88888888-8888-8888-8888-888888888888"
    r1 = _post(api_client, _valid_body(product), key)
    assert r1.status_code == status.HTTP_201_CREATED
    body2 = dict(_valid_body(product), quantity="20")
    r2 = _post(api_client, body2, key)
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert StockMovement.objects.filter(product=product).count() == 1


def test_second_opening_409(api_client):
    product = make_product(product_code="API-9")
    r1 = _post(api_client, _valid_body(product), "99999999-9999-9999-9999-999999999999")
    assert r1.status_code == status.HTTP_201_CREATED
    r2 = _post(api_client, _valid_body(product), "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    assert r2.status_code == status.HTTP_409_CONFLICT
    assert r2.json()["code"] == "OPENING_NOT_ALLOWED"
    assert StockMovement.objects.filter(product=product).count() == 1
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == 1


@pytest.mark.parametrize("bad_qty", ["abc", "0", "-1", "1.0001"])
def test_quantity_invalid(api_client, bad_qty):
    product = make_product(product_code="API-10")
    body = _valid_body(product)
    body["quantity"] = bad_qty
    key = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "quantity" in response.json()["fields"]


def test_quantity_json_number_rejected(api_client):
    product = make_product(product_code="API-11")
    body = _valid_body(product)
    body["quantity"] = 10
    key = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "quantity" in response.json()["fields"]


def test_fractional_quantity_rejected_for_non_fractional_product(api_client):
    product = make_product(product_code="API-12", allow_fractional_qty=False)
    body = _valid_body(product)
    body["quantity"] = "1.5"
    key = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.parametrize("bad_cost", [None, "-1", "1.00001"])
def test_unit_cost_invalid(api_client, bad_cost):
    product = make_product(product_code="API-13")
    body = _valid_body(product)
    if bad_cost is None:
        del body["unit_cost"]
    else:
        body["unit_cost"] = bad_cost
    key = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "unit_cost" in response.json()["fields"]


def test_unit_cost_zero_accepted(api_client):
    product = make_product(product_code="API-14")
    body = _valid_body(product)
    body["unit_cost"] = "0"
    key = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_201_CREATED


def test_unknown_product_400_on_field_product(api_client):
    body = {"product": 999999, "quantity": "10", "unit_cost": "100"}
    key = "10101010-1010-1010-1010-101010101010"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "product" in response.json()["fields"]


def test_untracked_product_409(api_client):
    product = make_product(product_code="API-15", track_stock=False)
    key = "20202020-2020-2020-2020-202020202020"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "STOCK_NOT_TRACKED"


def test_inactive_product_accepted(api_client):
    product = make_product(product_code="API-16", is_active=False)
    key = "30303030-3030-3030-3030-303030303030"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED


def test_minimal_product_accepted(api_client):
    product = make_product(product_code="API-17")
    key = "40404040-4040-4040-4040-404040404040"
    response = _post(api_client, _valid_body(product), key)
    assert response.status_code == status.HTTP_201_CREATED


def test_product_detail_shows_stock_after_opening(api_client):
    product = make_product(product_code="API-18")
    key = "50505050-5050-5050-5050-505050505050"
    _post(api_client, _valid_body(product), key)
    response = api_client.get(f"/api/v1/products/{product.id}/")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["qty_on_hand"] == "10.000"
    assert data["avg_buying_price"] == "100.0000"


def test_pack_change_refused_after_stock(api_client):
    product = make_product(product_code="API-19")
    key = "60606060-6060-6060-6060-606060606060"
    _post(api_client, _valid_body(product), key)
    response = api_client.patch(
        f"/api/v1/products/{product.id}/",
        {"pack_size": 5},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "PACK_CHANGE_NOT_ALLOWED"


def test_no_movement_or_audit_after_rejected_request(api_client):
    product = make_product(product_code="API-20")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.opening_recorded").count()
    body = _valid_body(product)
    body["quantity"] = "abc"
    key = "70707070-7070-7070-7070-707070707070"
    _post(api_client, body, key)
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == audits_before


@pytest.mark.parametrize(
    "bad_qty", ["NaN", "Infinity", "-Infinity", "1e3", "1E-5", "+5", "٣", "10000000"]
)
def test_opening_quantity_hardening_rejected(api_client, bad_qty):
    product = make_product(product_code="API-J-1")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.opening_recorded").count()
    body = _valid_body(product)
    body["quantity"] = bad_qty
    key = "c1111111-c111-c111-c111-c11111111111"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "quantity" in response.json()["fields"]
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == audits_before


@pytest.mark.parametrize(
    "bad_cost", ["NaN", "Infinity", "-Infinity", "1e3", "1E-5", "+5", "٣", "10000000000"]
)
def test_opening_unit_cost_hardening_rejected(api_client, bad_cost):
    product = make_product(product_code="API-J-2")
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.opening_recorded").count()
    body = _valid_body(product)
    body["unit_cost"] = bad_cost
    key = "c2222222-c222-c222-c222-c22222222222"
    response = _post(api_client, body, key)
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "unit_cost" in response.json()["fields"]
    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.opening_recorded").count() == audits_before
