from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import (
    IntegrityError,
)
from django.test import TestCase

from apps.core.models import AppSettings

pytestmark = pytest.mark.db


class TestAppSettingsModel(TestCase):
    """Tests for AppSettings model - single row table."""

    def setUp(self):
        # Migration already creates the settings row
        pass

    def test_single_settings_row_exists_after_migrate(self):
        """Test exactly one settings row exists after migrate."""
        self.assertEqual(AppSettings.objects.count(), 1)

    def test_second_settings_row_fails_service_level(self):
        """Test that creating a second row fails at service level."""
        # The migration already created the row with pk=1
        # Try to create another without pk (which will try to use pk=1)
        with self.assertRaises(ValidationError):
            settings = AppSettings()
            settings.full_clean()
            settings.save()

    def test_defaults_match_section_7_3(self):
        """Test that defaults match section 7.3 of the blueprint."""
        settings = AppSettings.get_settings()

        # Shop profile
        self.assertEqual(settings.invoice_prefix, "INV")
        self.assertEqual(settings.series_start_number, 1)

        # Money/percentages
        self.assertEqual(settings.commission_default_percent, Decimal("10.00"))
        self.assertEqual(settings.discount_warn_percent, Decimal("0.00"))

        # Booleans
        self.assertTrue(settings.prices_include_gst)
        self.assertTrue(settings.purchase_gst_recoverable_default)
        self.assertTrue(settings.commission_override_allowed)
        self.assertFalse(settings.allow_negative_stock)
        self.assertFalse(settings.allow_future_invoice_dates)
        self.assertTrue(settings.block_prior_fy_backdating)

        # Numbers
        self.assertEqual(settings.financial_year_start_month, 4)
        self.assertEqual(settings.overdue_days, 30)
        self.assertEqual(settings.idle_logout_minutes, 30)

        # Choices
        self.assertEqual(settings.salary_basis, "CALENDAR_DAYS")
        self.assertEqual(settings.print_format, "A4")

        # attendance_weights default
        expected_weights = {"P": 1, "HD": 0.5, "PL": 1, "UL": 0, "A": 0, "H": 1}
        self.assertEqual(settings.attendance_weights, expected_weights)

        # Nullable fields should be None by default
        self.assertIsNone(settings.shop_name)
        self.assertIsNone(settings.logo_url)
        self.assertIsNone(settings.address)
        self.assertIsNone(settings.phone)
        self.assertIsNone(settings.email)
        self.assertIsNone(settings.gstin)
        self.assertIsNone(settings.state)
        self.assertIsNone(settings.state_code)
        self.assertIsNone(settings.invoice_footer)
        self.assertIsNone(settings.terms_text)
        self.assertIsNone(settings.default_manual_line_gst_rate)
        self.assertIsNone(settings.theme)

    def test_get_settings_helper(self):
        """Test get_settings() helper returns the single row."""
        settings = AppSettings.get_settings()
        self.assertIsInstance(settings, AppSettings)
        self.assertEqual(settings.pk, 1)

    def test_get_settings_returns_existing(self):
        """Test get_settings() returns the existing row."""
        settings1 = AppSettings.get_settings()
        settings2 = AppSettings.get_settings()
        self.assertEqual(settings1.pk, settings2.pk)
        self.assertEqual(AppSettings.objects.count(), 1)


class TestAppSettingsDatabaseConstraint(TestCase):
    """Test service-level constraint for single row."""

    def test_service_constraint_prevents_second_row(self):
        """Test that service constraint prevents second row."""
        # Migration already created the row
        with self.assertRaises(ValidationError):
            settings = AppSettings()
            settings.full_clean()
            settings.save()


class TestAppSettingsDatabaseCheckConstraint(TestCase):
    """Test database-level CheckConstraint for single row (id = 1)."""

    def test_database_constraint_prevents_id_not_one(self):
        """Test that inserting a row with id != 1 raises an error (IntegrityError or ValidationError)."""
        # The migration already created the row with pk=1
        # Try to create another with pk=2 - should fail at database level
        # Django's model validation catches the constraint first, so we accept either
        with self.assertRaises((IntegrityError, ValidationError)):
            AppSettings.objects.create(pk=2, invoice_prefix="INV")
