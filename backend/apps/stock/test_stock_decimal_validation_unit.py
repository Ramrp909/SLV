"""Unit tests for _validate_decimal_string (no database access).

Pins the current behaviour of the shared decimal-string validator used by both
stock request serializers: JSON numbers, non-strings, empty/whitespace-only,
non-numeric text, signs, exponents, NaN/Infinity, non-ASCII digits and
integer-digit limits must all be rejected before any parse.
"""

from decimal import Decimal

import pytest
from rest_framework import serializers

from apps.stock.serializers import _validate_decimal_string

pytestmark = pytest.mark.unit

_QUANTITY = {"field": "quantity", "zero_allowed": False, "max_decimals": 3, "max_integer_digits": 7}
_UNIT_COST = {
    "field": "unit_cost",
    "zero_allowed": True,
    "max_decimals": 4,
    "max_integer_digits": 10,
}


def _validate(text, config):
    return _validate_decimal_string(text, text, **config)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("5", "5"),
        (" 5 ", "5"),  # surrounding whitespace is trimmed
        ("1", "1"),
        ("1.000", "1.000"),
        ("9999999.999", "9999999.999"),  # 7 integer digits, 3 decimals: at the limit
    ],
)
def test_quantity_valid(text, expected):
    assert _validate(text, _QUANTITY) == Decimal(expected)


@pytest.mark.parametrize(
    "text,message",
    [
        ("", "quantity is required"),
        ("   ", "quantity is required"),
        ("abc", "quantity must be a valid decimal number"),
        ("0", "quantity must be greater than zero"),
        ("-1", "quantity must be a valid decimal number"),  # sign rejected by pattern
        ("1.0001", "quantity must have at most 3 decimal places"),
        ("1.00001", "quantity must have at most 3 decimal places"),
        ("1e3", "quantity must be a valid decimal number"),  # exponent rejected
        ("1E-5", "quantity must be a valid decimal number"),  # exponent rejected
        ("+5", "quantity must be a valid decimal number"),  # sign rejected
        ("NaN", "quantity must be a valid decimal number"),  # not a plain decimal
        ("Infinity", "quantity must be a valid decimal number"),
        ("٣", "quantity must be a valid decimal number"),  # Arabic-Indic digit
        ("10000000", "quantity value too large"),  # 8 integer digits > 7
    ],
)
def test_quantity_invalid(text, message):
    with pytest.raises(serializers.ValidationError, match=message):
        _validate(text, _QUANTITY)


def test_quantity_json_number_rejected():
    with pytest.raises(serializers.ValidationError, match="quantity must be sent as a JSON string"):
        _validate_decimal_string(5, "5", **_QUANTITY)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("0", "0"),
        ("0.0000", "0.0000"),  # zero allowed
        ("5", "5"),
        ("1.0000", "1.0000"),
        ("9999999999.9999", "9999999999.9999"),  # 10 integer digits, 4 decimals: at the limit
    ],
)
def test_unit_cost_valid(text, expected):
    assert _validate(text, _UNIT_COST) == Decimal(expected)


@pytest.mark.parametrize(
    "text,message",
    [
        ("", "unit_cost is required"),
        ("   ", "unit_cost is required"),
        ("abc", "unit_cost must be a valid decimal number"),
        ("-1", "unit_cost must be a valid decimal number"),  # sign rejected by pattern
        ("1.00001", "unit_cost must have at most 4 decimal places"),
        ("1e3", "unit_cost must be a valid decimal number"),  # exponent rejected
        ("+5", "unit_cost must be a valid decimal number"),  # sign rejected
        ("NaN", "unit_cost must be a valid decimal number"),  # not a plain decimal
        ("Infinity", "unit_cost must be a valid decimal number"),
        ("٣", "unit_cost must be a valid decimal number"),  # Arabic-Indic digit
        ("10000000000", "unit_cost value too large"),  # 11 integer digits > 10
    ],
)
def test_unit_cost_invalid(text, message):
    with pytest.raises(serializers.ValidationError, match=message):
        _validate(text, _UNIT_COST)


def test_unit_cost_json_number_rejected():
    with pytest.raises(
        serializers.ValidationError, match="unit_cost must be sent as a JSON string"
    ):
        _validate_decimal_string(50, "50", **_UNIT_COST)
