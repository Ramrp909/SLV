from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.core.models import GstRate
from apps.core.validators import validate_gst_rate

pytestmark = pytest.mark.db


class TestGstRateModel(TestCase):
    """Tests for GstRate model."""

    def setUp(self):
        # Migration already creates the 0.00 rate
        pass

    def test_migration_created_only_zero_rate(self):
        """Test that migration creates ONLY the 0.00 rate."""
        rates = GstRate.objects.all()
        self.assertEqual(rates.count(), 1)
        rate = rates.first()
        self.assertEqual(rate.rate, Decimal("0.00"))
        self.assertEqual(rate.label, "Exempt")
        self.assertTrue(rate.is_active)

    def test_create_new_rate(self):
        """Test creating a new GST rate."""
        rate = GstRate.objects.create(rate=Decimal("18.00"), label="Standard", is_active=True)
        self.assertEqual(rate.rate, Decimal("18.00"))
        self.assertTrue(rate.is_active)

    def test_duplicate_rate_rejected(self):
        """Test that duplicate rate is rejected."""
        with self.assertRaises(ValidationError):
            GstRate.objects.create(rate=Decimal("0.00"), label="Duplicate", is_active=True)

    def test_rate_between_0_and_100(self):
        """Test rate must be between 0 and 100."""
        # Valid rates
        GstRate.objects.create(rate=Decimal("5.00"), label="Low", is_active=True)
        GstRate.objects.create(rate=Decimal("100.00"), label="Hundred", is_active=True)

    def test_deactivate_rate(self):
        """Test deactivating a rate."""
        rate = GstRate.objects.create(rate=Decimal("5.00"), label="Low", is_active=True)
        rate.is_active = False
        rate.save()
        rate.refresh_from_db()
        self.assertFalse(rate.is_active)

    def test_rate_value_cannot_be_changed(self):
        """Test that rate value cannot be changed after creation."""
        rate = GstRate.objects.create(rate=Decimal("12.00"), label="Twelve", is_active=True)
        rate.rate = Decimal("18.00")
        with self.assertRaises(ValidationError):
            rate.full_clean()


class TestGstRateValidators(TestCase):
    """Tests for validate_gst_rate function."""

    def setUp(self):
        # Migration already creates 0.00 rate
        GstRate.objects.create(rate=Decimal("18.00"), label="Standard", is_active=True)
        GstRate.objects.create(rate=Decimal("5.00"), label="Low", is_active=False)

    def test_validate_active_rate(self):
        """Test validating an active approved rate returns the GstRate object."""
        rate = validate_gst_rate(Decimal("18.00"))
        self.assertIsInstance(rate, GstRate)
        self.assertEqual(rate.rate, Decimal("18.00"))
        self.assertTrue(rate.is_active)

    def test_validate_zero_rate(self):
        """Test validating 0.00 rate works."""
        rate = validate_gst_rate(Decimal("0.00"))
        self.assertEqual(rate.rate, Decimal("0.00"))

    def test_validate_deactivated_rate_fails(self):
        """Test that a deactivated rate fails validation."""
        with self.assertRaises(ValidationError) as cm:
            validate_gst_rate(Decimal("5.00"))
        self.assertEqual(cm.exception.code, "GST_RATE_NOT_APPROVED")

    def test_validate_nonexistent_rate_fails(self):
        """Test that a non-existent rate fails validation."""
        with self.assertRaises(ValidationError) as cm:
            validate_gst_rate(Decimal("28.00"))
        self.assertEqual(cm.exception.code, "GST_RATE_NOT_APPROVED")

    def test_validate_none_handling(self):
        """Test None handling - should raise ValidationError."""
        with self.assertRaises(ValidationError) as cm:
            validate_gst_rate(None)
        self.assertEqual(cm.exception.code, "GST_RATE_NOT_APPROVED")
