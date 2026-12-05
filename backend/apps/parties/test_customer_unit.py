"""Unit tests for parties Customer validation helpers (pure logic, no database)."""

import pytest
from common.validators import normalize_gstin, normalize_phone, validate_gstin, validate_phone
from django.core.exceptions import ValidationError

from apps.parties.models import Customer
from apps.parties.services import gstin_state_code_warning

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


def test_normalize_phone_strips_spaces_and_prefix():
    assert normalize_phone("+91 98765 43210") == "9876543210"


def test_validate_gstin_accepts_valid_format():
    assert validate_gstin("06AAAPC0000Q1ZS") == "06AAAPC0000Q1ZS"


def test_validate_gstin_lowercase_is_uppercased():
    assert validate_gstin("27aapfu0939r1zb") == "27AAPFU0939R1ZB"


def test_validate_gstin_rejects_invalid():
    for value in ("INVALID", "06AAAPC0000Q1Z", "06AAAPC0000Q1ZS1"):
        try:
            validate_gstin(value)
        except ValidationError:
            continue
        raise AssertionError(f"expected ValidationError for {value!r}")


def test_validate_gstin_none_and_blank_allowed():
    assert validate_gstin(None) is None
    assert validate_gstin("") == ""


def test_normalize_gstin_uppercases_and_removes_spaces():
    assert normalize_gstin(" 27 aapfu 0939 r1zb ") == "27AAPFU0939R1ZB"


def test_gstin_state_code_warning_none_when_missing():
    assert gstin_state_code_warning(None, "06") is None
    assert gstin_state_code_warning("06AAAPC0000Q1ZS", None) is None
    assert gstin_state_code_warning(None, None) is None


def test_gstin_state_code_warning_none_when_matching():
    assert gstin_state_code_warning("06AAAPC0000Q1ZS", "06") is None
    assert gstin_state_code_warning("27AAPFU0939R1ZB", "27") is None


def test_gstin_state_code_warning_message_on_mismatch():
    assert (
        gstin_state_code_warning("06AAAPC0000Q1ZS", "27")
        == "GSTIN state code does not match the selected state code."
    )
    assert (
        gstin_state_code_warning("27AAPFU0939R1ZB", "06")
        == "GSTIN state code does not match the selected state code."
    )


def test_customer_clean_normalises_name_phone_gstin():
    customer = Customer(
        name="  rao   paints  ",
        phone="+91 98765 43210",
        gstin=" 27 aapfu 0939 r1zb ",
        state_code="27",
    )
    customer.clean()
    assert customer.name == "rao paints"
    assert customer.phone == "9876543210"
    assert customer.gstin == "27AAPFU0939R1ZB"
    assert customer.state_code == "27"
