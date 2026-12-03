"""Error mapping for the purchasing app.

Maps :class:`~apps.purchasing.services.PurchaseError` (and stock errors raised
by ``StockService``) to an HTTP status and the standard API error body.
"""

from common.errors import (
    GST_RATE_NOT_APPROVED,
    INSUFFICIENT_STOCK,
    PAYMENT_EXCEEDS_DUE,
    PRODUCT_NOT_BILLING_READY,
    STOCK_NOT_TRACKED,
    VALIDATION_ERROR,
)
from rest_framework import status
from rest_framework.response import Response

from apps.purchasing.services import CompanyPaymentError, PurchaseError
from apps.stock.exceptions import StockError

# Stock-related errors map to HTTP 409; everything else is a 400 validation error.
_409_CODES = frozenset({INSUFFICIENT_STOCK, STOCK_NOT_TRACKED})
_BUSINESS_CODES = frozenset({GST_RATE_NOT_APPROVED, PRODUCT_NOT_BILLING_READY, PAYMENT_EXCEEDS_DUE})


def purchase_error_response(error: PurchaseError) -> tuple[int, dict]:
    """Return ``(HTTP status, standard error body)`` for a PurchaseError."""
    if error.code in _409_CODES:
        http_status = status.HTTP_409_CONFLICT
        body_code = error.code
    else:
        http_status = status.HTTP_400_BAD_REQUEST
        body_code = error.code if error.code in _BUSINESS_CODES else VALIDATION_ERROR
    body = {
        "code": body_code,
        "message": error.message,
        "fields": dict(error.fields or {}),
    }
    return http_status, body


def company_payment_error_response(error: CompanyPaymentError) -> tuple[int, dict]:
    """Return ``(HTTP status, standard error body)`` for a CompanyPaymentError."""
    http_status = status.HTTP_400_BAD_REQUEST
    body_code = error.code if error.code in _BUSINESS_CODES else VALIDATION_ERROR
    body = {
        "code": body_code,
        "message": error.message,
        "fields": dict(error.fields or {}),
    }
    return http_status, body


def stock_error_response(error: StockError) -> tuple[int, dict]:
    """Return ``(HTTP status, standard error body)`` for a StockError."""
    if error.code in _409_CODES:
        http_status = status.HTTP_409_CONFLICT
        body_code = error.code
    else:
        http_status = status.HTTP_400_BAD_REQUEST
        body_code = VALIDATION_ERROR
    body = {
        "code": body_code,
        "message": error.message,
        "fields": dict(error.fields or {}),
    }
    return http_status, body


def serializer_error_response(errors: dict) -> Response:
    """Build the standard error body from DRF serializer errors.

    Nested structures (e.g. ``ListField`` child errors) are flattened into a
    clean single-line message under the top-level field key so the response
    never contains a raw ``ErrorDetail`` repr.
    """

    def _flatten(error) -> str:
        if isinstance(error, list):
            if error:
                return str(error[0])
            return ""
        if isinstance(error, dict):
            parts = []
            for key, value in error.items():
                parts.append(f"{key}: {_flatten(value)}")
            return "; ".join(parts)
        return str(error)

    fields: dict = {}
    for field, error_list in errors.items():
        fields[field] = _flatten(error_list)
    return Response(
        {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
        status=status.HTTP_400_BAD_REQUEST,
    )
