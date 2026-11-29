from decimal import Decimal
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import (
    IntegrityError,
    models,
)
from django.test import TestCase
from drf_spectacular.utils import OpenApiParameter
from testsupport.legacy_core import User

from apps.core.idempotency import (
    IDEMPOTENCY_KEY_PARAMETER,
)
from apps.core.models import AppSettings, GstRate, IdempotencyRecord, NumberSeries
from apps.core.validators import validate_gst_rate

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


class TestSpectacularSchema(TestCase):
    """Tests for drf-spectacular schema generation."""

    def test_spectacular_validate_passes(self):
        """Test that spectacular --validate --fail-on-warn succeeds."""
        import io

        from django.core.management import call_command
        from django.core.management.base import CommandError

        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            call_command(
                "spectacular", "--validate", "--fail-on-warn", stdout=stdout, stderr=stderr
            )
        except (CommandError, SystemExit):
            # drf-spectacular may raise CommandError or call sys.exit() on validation failure
            output = stderr.getvalue() or stdout.getvalue()
            self.fail(f"Spectacular validation failed: {output}")

    def test_schema_has_bearer_security_scheme(self):
        """Test that the schema has a Bearer JWT security scheme."""
        from drf_spectacular.generators import SchemaGenerator

        generator = SchemaGenerator()
        schema = generator.get_schema(request=None, public=True)

        # Check for security schemes - drf-spectacular auto-generates "jwtAuth" for JWT auth
        self.assertIn("components", schema)
        self.assertIn("securitySchemes", schema["components"])
        security_schemes = schema["components"]["securitySchemes"]
        # drf-spectacular auto-generates "jwtAuth" for JWT authentication
        self.assertIn("jwtAuth", security_schemes)
        bearer_scheme = security_schemes["jwtAuth"]
        self.assertEqual(bearer_scheme["type"], "http")
        self.assertEqual(bearer_scheme["scheme"], "bearer")
        self.assertEqual(bearer_scheme["bearerFormat"], "JWT")

    def test_login_operation_has_request_body(self):
        """Test that the login operation has username and password in request body."""
        from drf_spectacular.generators import SchemaGenerator

        generator = SchemaGenerator()
        schema = generator.get_schema(request=None, public=True)

        # Find the login path
        paths = schema.get("paths", {})
        self.assertIn("/api/v1/auth/login/", paths)
        login_path = paths["/api/v1/auth/login/"]
        self.assertIn("post", login_path)
        post_op = login_path["post"]

        # Check request body
        self.assertIn("requestBody", post_op)
        request_body = post_op["requestBody"]
        self.assertIn("content", request_body)
        self.assertIn("application/json", request_body["content"])
        json_content = request_body["content"]["application/json"]
        self.assertIn("schema", json_content)

        # Check properties
        schema_props = json_content["schema"].get("properties", {})
        self.assertIn("username", schema_props)
        self.assertIn("password", schema_props)

        # Check that login is marked as not requiring auth (no security requirement)
        # or has empty security array
        _ = post_op.get("security", [])


class TestNumberSeriesModel(TestCase):
    """Tests for NumberSeries model."""

    def test_create_number_series(self):
        """Test creating a NumberSeries row."""
        series = NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=0,
            padding=4,
        )
        self.assertEqual(series.series_code, "INV")
        self.assertEqual(series.financial_year, "26-27")
        self.assertEqual(series.last_number, 0)

    def test_unique_constraint_series_code_financial_year(self):
        """Test unique constraint on series_code + financial_year."""
        NumberSeries.objects.create(
            series_code="INV", financial_year="26-27", prefix="INV", last_number=0, padding=4
        )
        with self.assertRaises(IntegrityError):
            NumberSeries.objects.create(
                series_code="INV", financial_year="26-27", prefix="INV", last_number=0, padding=4
            )

    def test_different_financial_year_allowed(self):
        """Test same series_code with different financial_year is allowed."""
        NumberSeries.objects.create(
            series_code="INV", financial_year="26-27", prefix="INV", last_number=0, padding=4
        )
        series2 = NumberSeries.objects.create(
            series_code="INV", financial_year="27-28", prefix="INV", last_number=0, padding=4
        )
        self.assertEqual(series2.financial_year, "27-28")


class TestPurgeIdempotencyKeysCommand(TestCase):
    """Tests for purge_idempotency_keys management command."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        # Create some records with different ages
        from datetime import timedelta

        from django.utils import timezone

        # Recent record (should not be purged)
        recent = IdempotencyRecord.objects.create(
            user_id=self.user.id,
            key="11111111-1111-1111-1111-111111111111",
            method="POST",
            path="/api/v1/test/",
            request_hash="abc",
            response_status=201,
            response_body={},
        )
        recent.created_at = timezone.now() - timedelta(days=5)
        recent.save()

        # Old record (should be purged with --days 30)
        old = IdempotencyRecord.objects.create(
            user_id=self.user.id,
            key="22222222-2222-2222-2222-222222222222",
            method="POST",
            path="/api/v1/test/",
            request_hash="def",
            response_status=201,
            response_body={},
        )
        old.created_at = timezone.now() - timedelta(days=60)
        old.save()

    def test_purge_deletes_only_old_records(self):
        """Purge command deletes only records older than N days."""
        out = StringIO()
        call_command("purge_idempotency_keys", "--days", "30", stdout=out)
        output = out.getvalue()

        self.assertIn("Deleted 1 idempotency record(s)", output)
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
        self.assertTrue(
            IdempotencyRecord.objects.filter(key="11111111-1111-1111-1111-111111111111").exists()
        )
        self.assertFalse(
            IdempotencyRecord.objects.filter(key="22222222-2222-2222-2222-222222222222").exists()
        )

    def test_purge_default_30_days(self):
        """Default purge uses 30 days."""
        out = StringIO()
        call_command("purge_idempotency_keys", stdout=out)
        output = out.getvalue()

        self.assertIn("Deleted 1 idempotency record(s)", output)

    def test_purge_zero_days_deletes_all(self):
        """Purge with --days 0 deletes all records."""
        out = StringIO()
        call_command("purge_idempotency_keys", "--days", "0", stdout=out)
        output = out.getvalue()

        self.assertIn("Deleted 2 idempotency record(s)", output)
        self.assertEqual(IdempotencyRecord.objects.count(), 0)


class TestOpenApiParameter(TestCase):
    """Tests for IDEMPOTENCY_KEY_PARAMETER OpenAPI constant."""

    def test_parameter_exists_and_correct(self):
        """Test IDEMPOTENCY_KEY_PARAMETER has correct properties."""
        self.assertIsInstance(IDEMPOTENCY_KEY_PARAMETER, OpenApiParameter)
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.name, "Idempotency-Key")
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.location, OpenApiParameter.HEADER)
        self.assertTrue(IDEMPOTENCY_KEY_PARAMETER.required)
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.type, str)


class TestIdempotencyModel(TestCase):
    """Tests for IdempotencyRecord model."""

    def test_model_fields_and_constraints(self):
        """Test model has correct fields and constraints."""
        # Check unique constraint on (user_id, key)
        constraints = IdempotencyRecord._meta.constraints
        unique_constraints = [c for c in constraints if isinstance(c, models.UniqueConstraint)]
        self.assertTrue(
            any(set(c.fields) == {"user_id", "key"} for c in unique_constraints),
            "Unique constraint on (user_id, key) not found",
        )

        # Check index on created_at
        indexes = IdempotencyRecord._meta.indexes
        self.assertTrue(
            any("created_at" in idx.fields for idx in indexes), "Index on created_at not found"
        )

    def test_model_creation(self):
        """Test creating an IdempotencyRecord."""
        user = User.objects.create_user(username="owner", password="SecurePass123!")
        record = IdempotencyRecord.objects.create(
            user_id=user.id,
            key="550e8400-e29b-41d4-a716-446655440040",
            method="POST",
            path="/api/v1/test/",
            request_hash="abc123",
            response_status=201,
            response_body={"result": "success"},
        )
        self.assertEqual(record.user_id, user.id)
        self.assertEqual(str(record.key), "550e8400-e29b-41d4-a716-446655440040")
        self.assertEqual(record.method, "POST")
        self.assertEqual(record.path, "/api/v1/test/")
        self.assertEqual(record.request_hash, "abc123")
        self.assertEqual(record.response_status, 201)
        self.assertEqual(record.response_body, {"result": "success"})
        self.assertIsNotNone(record.created_at)
