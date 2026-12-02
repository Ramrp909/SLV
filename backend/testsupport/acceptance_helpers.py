"""Helpers for acceptance tests: login via the real API and small API builders.

All master data and stock movements are created through the real HTTP API.
The only direct database access here is reading AuditLog / StockMovement rows
(audit_entries / movement_rows), which the task brief explicitly allows.
"""

import itertools
import secrets
import uuid

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

LOGIN_URL = "/api/v1/auth/login/"

_OWNER_COUNTER = itertools.count(1)


def new_owner_client(username=None):
    """Create an owner user in the test DB, log in through POST
    /api/v1/auth/login/ and return a Bearer-authenticated APIClient."""
    User = get_user_model()
    if username is None:
        username = f"acc_owner_{next(_OWNER_COUNTER)}"
    password = secrets.token_urlsafe(16)
    User.objects.create_user(username=username, password=password)
    client = APIClient()
    response = client.post(LOGIN_URL, {"username": username, "password": password}, format="json")
    assert response.status_code == 200, response.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
    return client


def create_company_via_api(
    client, name, is_local=False, gstin=None, phone=None, notes=None, address=None
):
    data = {"name": name, "is_local": is_local}
    if gstin is not None:
        data["gstin"] = gstin
    if phone is not None:
        data["phone"] = phone
    if notes is not None:
        data["notes"] = notes
    if address is not None:
        data["address"] = address
    return client.post("/api/v1/companies/", data, format="json")


def create_product_via_api(
    client,
    company_id,
    product_code,
    product_type="Test Type",
    pack_size="1",
    pack_unit="PCS",
    selling_price=None,
    gst_rate=None,
    hsn_code=None,
    track_stock=True,
    is_active=True,
    **extra,
):
    data = {
        "product_code": product_code,
        "company": company_id,
        "product_type": product_type,
        "pack_size": pack_size,
        "pack_unit": pack_unit,
        "track_stock": track_stock,
        "is_active": is_active,
    }
    if selling_price is not None:
        data["selling_price"] = selling_price
    if gst_rate is not None:
        data["gst_rate"] = gst_rate
    if hsn_code is not None:
        data["hsn_code"] = hsn_code
    data.update(extra)
    return client.post("/api/v1/products/", data, format="json")


def approve_gst_rate_via_api(client, rate, label="test", is_active=True):
    data = {"rate": rate, "label": label, "is_active": is_active}
    return client.post("/api/v1/settings/gst-rates/", data, format="json")


def deactivate_gst_rate_via_api(client, rate_id):
    return client.put(f"/api/v1/settings/gst-rates/{rate_id}/", {"is_active": False}, format="json")


def opening_via_api(client, product_id, quantity, unit_cost, key, movement_date=None):
    data = {"product": product_id, "quantity": quantity, "unit_cost": unit_cost}
    if movement_date is not None:
        data["movement_date"] = movement_date
    return client.post(
        "/api/v1/stock/opening/",
        data,
        format="json",
        **{"HTTP_IDEMPOTENCY-KEY": key},
    )


def adjust_via_api(
    client,
    product_id,
    direction,
    quantity,
    reason_code,
    key,
    note="",
    unit_cost=None,
    movement_date=None,
):
    data = {
        "product": product_id,
        "direction": direction,
        "quantity": quantity,
        "reason_code": reason_code,
    }
    if note:
        data["note"] = note
    if unit_cost is not None:
        data["unit_cost"] = unit_cost
    if movement_date is not None:
        data["movement_date"] = movement_date
    return client.post(
        "/api/v1/stock/adjustments/",
        data,
        format="json",
        **{"HTTP_IDEMPOTENCY-KEY": key},
    )


def new_idempotency_key():
    return str(uuid.uuid4())


def audit_entries(action):
    """Read AuditLog rows for an action (allowed direct DB access)."""
    from apps.core.models import AuditLog

    return AuditLog.objects.filter(action=action)


def movement_rows(product_id):
    """Read StockMovement rows for a product (allowed direct DB access)."""
    from apps.stock.models import StockMovement

    return StockMovement.objects.filter(product_id=product_id).order_by("id")
