import pytest
from common.validators import validate_gstin, validate_phone
from django.core.exceptions import ValidationError
from django.test import TestCase

pytestmark = pytest.mark.unit


class TestValidators(TestCase):
    """Shared GSTIN and phone validators (common/validators.py)."""

    def test_valid_gstin_accepted_and_uppercased(self):
        self.assertEqual(validate_gstin("06aaapc0000q1zs"), "06AAAPC0000Q1ZS")
        self.assertEqual(validate_gstin(" 06 AAAPC 0000 Q 1 Z S "), "06AAAPC0000Q1ZS")
        self.assertEqual(validate_gstin("27AAPFU0939R1ZB"), "27AAPFU0939R1ZB")

    def test_gstin_wrong_length_rejected(self):
        with self.assertRaises(ValidationError):
            validate_gstin("06AAAPC0000Q1Z")  # 14 chars
        with self.assertRaises(ValidationError):
            validate_gstin("06AAAPC0000Q1ZSS")  # 16 chars

    def test_gstin_wrong_pattern_rejected(self):
        with self.assertRaises(ValidationError):
            validate_gstin("06AAAPC0000Q11ZB")  # position 13 must be Z
        with self.assertRaises(ValidationError):
            validate_gstin("06AAAPC0000Q1Z*")  # invalid final character

    def test_gstin_empty_allowed(self):
        self.assertEqual(validate_gstin(None), None)
        self.assertEqual(validate_gstin(""), "")
        self.assertEqual(validate_gstin("   "), "")

    def test_phone_variants_accepted(self):
        self.assertEqual(validate_phone("+91 98765 43210"), "9876543210")
        self.assertEqual(validate_phone("09876543210"), "9876543210")
        self.assertEqual(validate_phone("9876543210"), "9876543210")
        self.assertEqual(validate_phone("+919876543210"), "9876543210")

    def test_phone_invalid_rejected(self):
        with self.assertRaises(ValidationError):
            validate_phone("123")
        with self.assertRaises(ValidationError):
            validate_phone("+91 98765 4321")  # 9 digits
        with self.assertRaises(ValidationError):
            validate_phone("919876543210")  # 12 digits without +
        with self.assertRaises(ValidationError):
            validate_phone("abcdefghij")

    def test_phone_empty_allowed(self):
        self.assertEqual(validate_phone(None), None)
        self.assertEqual(validate_phone(""), "")
        self.assertEqual(validate_phone("   "), "")
