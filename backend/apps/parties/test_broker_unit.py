"""Unit tests for parties Broker validation helpers (pure logic, no database)."""

import pytest
from common.validators import validate_phone
from django.core.exceptions import ValidationError

from apps.parties.models import Broker

pytestmark = pytest.mark.unit


def test_validate_phone_accepts_ten_digits():
    assert validate_phone("9876543210") == "9876543210"


def test_validate_phone_normalises_plus91_and_leading_zero():
    assert validate_phone("+91 98765 43210") == "9876543210"
    assert validate_phone("09876543210") == "9876543210"


def test_validate_phone_rejects_short_and_invalid():
    for value in ("123456789", "12345678901", "abcdefghij"):
        try:
            validate_phone(value)
        except ValidationError:
            continue
        raise AssertionError(f"expected ValidationError for {value!r}")


def test_validate_phone_none_returns_none():
    assert validate_phone(None) is None


def test_broker_clean_normalises_name_phone():
    broker = Broker(
        name="  rao   broking  ",
        phone="+91 98765 43210",
    )
    broker.clean()
    assert broker.name == "rao broking"
    assert broker.phone == "9876543210"
