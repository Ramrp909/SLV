"""Error mapping for the stock app.

Maps a :class:`~apps.stock.exceptions.StockError` to an HTTP status code and the
standard API error body ``{"code", "message", "fields"}``. Never leaks internal
text beyond the error's own message.
"""

from common.errors import (
    FUTURE_DATE_NOT_ALLOWED,
    INSUFFICIENT_STOCK,
    OPENING_NOT_ALLOWED,
    STOCK_NOT_TRACKED,
    VALIDATION_ERROR,
)
from rest_framework import status
from rest_framework.response import Response

from apps.stock.exceptions import StockError

# StockError codes that map to HTTP 409. Any other StockError code maps to
# HTTP 400 with code VALIDATION_ERROR.
_409_CODES = frozenset({INSUFFICIENT_STOCK, STOCK_NOT_TRACKED, OPENING_NOT_ALLOWED})


def stock_error_response(error: StockError) -> tuple[int, dict]:
    """Return ``(HTTP status, standard error body)`` for a StockError.

    The body code is the error's own code for the recognised 409 codes, and
    VALIDATION_ERROR for every other code. Field names are carried verbatim.
    """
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

    A future-date error on ``movement_date`` is promoted to the top-level
    code ``FUTURE_DATE_NOT_ALLOWED``; everything else is ``VALIDATION_ERROR``.
    """
    fields: dict = {}
    top_code = VALIDATION_ERROR
    for field, error_list in errors.items():
        message = ""
        code = VALIDATION_ERROR
        if isinstance(error_list, list) and error_list:
            first = error_list[0]
            if getattr(first, "code", None):
                code = first.code
            message = str(first)
        elif getattr(error_list, "code", None):
            code = error_list.code
            message = str(error_list)
        else:
            message = str(error_list)
        fields[field] = message
        if field == "movement_date" and code == FUTURE_DATE_NOT_ALLOWED:
            top_code = FUTURE_DATE_NOT_ALLOWED
    return Response(
        {"code": top_code, "message": "Validation failed", "fields": fields},
        status=status.HTTP_400_BAD_REQUEST,
    )
