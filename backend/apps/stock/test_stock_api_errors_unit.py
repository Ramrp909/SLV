"""Unit tests for apps/stock/api_errors.py - pure logic, no database."""

import pytest
from common.errors import (
    INSUFFICIENT_STOCK,
    OPENING_NOT_ALLOWED,
    STOCK_NOT_TRACKED,
    VALIDATION_ERROR,
)
from rest_framework import status

from apps.stock.api_errors import stock_error_response
from apps.stock.exceptions import StockError

pytestmark = pytest.mark.unit


def _err(code, message, fields=None):
    return StockError(code, message, fields or {})


def test_validation_error_400_carries_fields():
    status_code, body = stock_error_response(
        _err(VALIDATION_ERROR, "quantity must be a Decimal", {"quantity": "must be a Decimal"})
    )
    assert status_code == status.HTTP_400_BAD_REQUEST
    assert body == {
        "code": VALIDATION_ERROR,
        "message": "quantity must be a Decimal",
        "fields": {"quantity": "must be a Decimal"},
    }


def test_insufficient_stock_409():
    status_code, body = stock_error_response(
        _err(
            INSUFFICIENT_STOCK, "Insufficient stock for X", {"product_id": "1", "product_code": "X"}
        )
    )
    assert status_code == status.HTTP_409_CONFLICT
    assert body["code"] == INSUFFICIENT_STOCK
    assert body["message"] == "Insufficient stock for X"
    assert body["fields"] == {"product_id": "1", "product_code": "X"}


def test_stock_not_tracked_409():
    status_code, body = stock_error_response(
        _err(STOCK_NOT_TRACKED, "Product X does not track stock", {"product_code": "X"})
    )
    assert status_code == status.HTTP_409_CONFLICT
    assert body["code"] == STOCK_NOT_TRACKED


def test_opening_not_allowed_409():
    status_code, body = stock_error_response(
        _err(OPENING_NOT_ALLOWED, "Opening stock not allowed for X", {"product_id": "1"})
    )
    assert status_code == status.HTTP_409_CONFLICT
    assert body["code"] == OPENING_NOT_ALLOWED


def test_unknown_code_400_validation_error():
    status_code, body = stock_error_response(_err("SOME_OTHER_CODE", "boom", {}))
    assert status_code == status.HTTP_400_BAD_REQUEST
    assert body["code"] == VALIDATION_ERROR
    assert body["message"] == "boom"
    assert body["fields"] == {}


def test_no_internal_text_leaked():
    status_code, body = stock_error_response(_err(VALIDATION_ERROR, "real message", {"x": "y"}))
    assert status_code == status.HTTP_400_BAD_REQUEST
    assert body["message"] == "real message"
    payload = str(body)
    assert "traceback" not in payload.lower()
    assert "Traceback" not in payload
