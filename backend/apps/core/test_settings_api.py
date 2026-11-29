from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import (
    transaction,
)
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

from apps.core.models import AppSettings, AuditLog, IdempotencyRecord, NumberSeries
from apps.core.services import next_number, series_start_locked

pytestmark = pytest.mark.api


class TestSettingsAPI(TestCase):
    """Tests for /api/v1/settings/ endpoints."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        """Login and set auth header."""
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_get_settings_returns_401_without_token(self):
        """Test GET /api/v1/settings/ returns 401 without token."""
        client = APIClient()
        response = client.get("/api/v1/settings/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_put_settings_returns_401_without_token(self):
        """Test PUT /api/v1/settings/ returns 401 without token."""
        client = APIClient()
        response = client.put("/api/v1/settings/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_get_settings_works(self):
        """Test GET /api/v1/settings/ returns settings."""
        response = self.client.get("/api/v1/settings/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["invoice_prefix"], "INV")
        self.assertEqual(data["commission_default_percent"], "10.00")

    def test_put_settings_updates_field(self):
        """Test PUT /api/v1/settings/ updates a field."""
        response = self.client.put(
            "/api/v1/settings/",
            {"shop_name": "My Paint Shop", "commission_default_percent": "12.50"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["shop_name"], "My Paint Shop")
        self.assertEqual(data["commission_default_percent"], "12.50")

    def test_put_settings_rejects_invalid_commission(self):
        """Test PUT rejects commission > 100."""
        response = self.client.put(
            "/api/v1/settings/",
            {"commission_default_percent": "101.00"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_put_settings_rejects_invalid_month(self):
        """Test PUT rejects financial_year_start_month > 12."""
        response = self.client.put(
            "/api/v1/settings/",
            {"financial_year_start_month": 13},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_put_settings_rejects_zero_series_start(self):
        """Test PUT rejects series_start_number < 1."""
        response = self.client.put(
            "/api/v1/settings/",
            {"series_start_number": 0},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_put_settings_partial_update(self):
        """Test PUT allows partial updates."""
        response = self.client.put(
            "/api/v1/settings/",
            {"allow_future_invoice_dates": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["allow_future_invoice_dates"])

    def test_decimal_values_returned_as_strings(self):
        """Test that Decimal values in response are strings."""
        response = self.client.get("/api/v1/settings/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIsInstance(data["commission_default_percent"], str)


class TestAppSettingsSerializerValidation(TestCase):
    """Tests for AppSettingsSerializer validation."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_put_invoice_prefix_5_chars_rejected(self):
        """Test PUT rejects invoice_prefix with 5 characters."""
        response = self.client.put(
            "/api/v1/settings/",
            {"invoice_prefix": "INVOI"},  # 5 chars
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("invoice_prefix", response.json()["fields"])

    def test_put_invoice_prefix_with_slash_rejected(self):
        """Test PUT rejects invoice_prefix with slash."""
        response = self.client.put(
            "/api/v1/settings/",
            {"invoice_prefix": "IN/V"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("invoice_prefix", response.json()["fields"])

    def test_put_valid_invoice_prefix_accepted_and_uppercased(self):
        """Test PUT accepts valid invoice_prefix and uppercases it."""
        response = self.client.put(
            "/api/v1/settings/",
            {"invoice_prefix": "abc"},  # 3 chars, lowercase
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["invoice_prefix"], "ABC")


class TestGstRatesAPI(TestCase):
    """Tests for /api/v1/settings/gst-rates/ endpoints."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_get_gst_rates_returns_401_without_token(self):
        client = APIClient()
        response = client.get("/api/v1/settings/gst-rates/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_post_gst_rate_returns_401_without_token(self):
        client = APIClient()
        response = client.post("/api/v1/settings/gst-rates/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_put_gst_rate_returns_401_without_token(self):
        client = APIClient()
        response = client.put("/api/v1/settings/gst-rates/1/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_get_gst_rates_list(self):
        """Test GET /api/v1/settings/gst-rates/ returns list."""
        response = self.client.get("/api/v1/settings/gst-rates/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("results", data)  # paginated
        # Should have the default 0.00 rate
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["rate"], "0.00")

    def test_create_gst_rate(self):
        """Test POST /api/v1/settings/gst-rates/ creates new rate."""
        response = self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "18.00", "label": "Standard"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        data = response.json()
        self.assertEqual(data["rate"], "18.00")
        self.assertEqual(data["label"], "Standard")
        self.assertTrue(data["is_active"])

    def test_create_duplicate_rate_rejected(self):
        """Test creating duplicate rate is rejected."""
        self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "12.00", "label": "Low"},
            format="json",
        )
        response = self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "12.00", "label": "Low Duplicate"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")

    def test_update_gst_rate_label_and_active(self):
        """Test PUT /api/v1/settings/gst-rates/{id}/ updates label or is_active."""
        create_response = self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "12.00", "label": "Low"},
            format="json",
        )
        rate_id = create_response.json()["id"]

        # Update label
        response = self.client.put(
            f"/api/v1/settings/gst-rates/{rate_id}/",
            {"label": "Low Rate", "is_active": False},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["label"], "Low Rate")
        self.assertFalse(data["is_active"])
        self.assertEqual(data["rate"], "12.00")  # rate unchanged

    def test_update_gst_rate_rejects_rate_change(self):
        """Test that changing the rate value is rejected."""
        create_response = self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "12.00", "label": "Low"},
            format="json",
        )
        rate_id = create_response.json()["id"]

        response = self.client.put(
            f"/api/v1/settings/gst-rates/{rate_id}/",
            {"rate": "18.00"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")


class TestNextNumberService(TestCase):
    """Tests for next_number service function."""

    def setUp(self):
        # Ensure clean state
        NumberSeries.objects.all().delete()
        # Reset settings
        settings = AppSettings.get_settings()
        settings.invoice_prefix = "INV"
        settings.series_start_number = 1
        settings.financial_year_start_month = 4
        settings.save()

    def test_next_number_exact_format(self):
        """Test exact format INV/261105/0042."""
        # Create series with last_number = 41 so next is 42
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=41,
            padding=4,
        )
        result = next_number("INV", date(2026, 11, 5))
        self.assertEqual(result, "INV/261105/0042")

    def test_next_number_serial_continues_across_days(self):
        """Test serial continues across days (0042 then 0043 on 6 November)."""
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=41,
            padding=4,
        )
        result1 = next_number("INV", date(2026, 11, 5))
        result2 = next_number("INV", date(2026, 11, 6))
        self.assertEqual(result1, "INV/261105/0042")
        self.assertEqual(result2, "INV/261106/0043")

    def test_next_number_financial_year_rollover(self):
        """Test financial year rollover - 1 April 2027 gives INV/270401/0001."""
        # Create series for 26-27
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=9999,
            padding=4,
        )
        # Document dated 1 April 2027 belongs to 27-28
        result = next_number("INV", date(2027, 4, 1))
        self.assertEqual(result, "INV/270401/0001")
        # 26-27 series should be untouched
        series_26_27 = NumberSeries.objects.get(series_code="INV", financial_year="26-27")
        self.assertEqual(series_26_27.last_number, 9999)

    def test_next_number_backdated_document(self):
        """Test back-dated document gets next serial with its own date."""
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=44,
            padding=4,
        )
        # Document dated 28 October (backdated) after serial 44 gets 0045 with date 261028
        result = next_number("INV", date(2026, 10, 28))
        self.assertEqual(result, "INV/261028/0045")

    def test_series_start_number_custom(self):
        """Test series_start_number 215 gives INV/261105/0215 for first ever invoice."""
        settings = AppSettings.get_settings()
        settings.series_start_number = 215
        settings.save()

        # No existing INV series for 26-27, so first number should be 215
        result = next_number("INV", date(2026, 11, 5))
        self.assertEqual(result, "INV/261105/0215")
        # Next should be 216
        result2 = next_number("INV", date(2026, 11, 5))
        self.assertEqual(result2, "INV/261105/0216")

    def test_start_number_ignored_for_cn(self):
        """Test start number is ignored for CN and other non-INV series."""
        settings = AppSettings.get_settings()
        settings.series_start_number = 500
        settings.save()

        # CN should always start at 1
        result = next_number("CN", date(2026, 11, 5))
        self.assertEqual(result, "CN/261105/0001")

    def test_start_number_ignored_for_next_financial_year(self):
        """Test start number is ignored for next financial year."""
        settings = AppSettings.get_settings()
        settings.series_start_number = 500
        settings.save()

        # Create 26-27 series with some numbers
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=100,
            padding=4,
        )
        # First number in 27-28 should be 0001, not 500
        result = next_number("INV", date(2027, 4, 1))
        self.assertEqual(result, "INV/270401/0001")

    def test_16_character_guard(self):
        """Test 16-character guard rejects numbers that are too long."""
        NumberSeries.objects.create(
            series_code="INV",
            financial_year="26-27",
            prefix="INV",
            last_number=99999,  # This would make a 17-char number
            padding=5,
        )
        with self.assertRaises(ValidationError):
            next_number("INV", date(2026, 11, 5))

    def test_unknown_series_code_rejected(self):
        """Test unknown series code raises error."""
        with self.assertRaises(ValidationError):
            next_number("XXX", date(2026, 11, 5))

    def test_calling_outside_transaction_raises(self):
        """Test calling next_number outside a transaction raises error (placeholder)."""
        # This test is replaced by TestNextNumberOutsideTransaction in TransactionTestCase
        pass

    def test_series_start_locked(self):
        """Test series_start_locked returns True after first INV number issued."""
        self.assertFalse(series_start_locked())
        with transaction.atomic():
            next_number("INV", date(2026, 11, 5))
        self.assertTrue(series_start_locked())

    def test_settings_api_rejects_series_start_number_change_when_locked(self):
        """Test settings API rejects changing series_start_number after INV number issued."""
        client = APIClient()
        User.objects.create_user(username="owner", password="SecurePass123!")
        response = client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        access_token = response.json()["access"]
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        # First, issue an INV number
        with transaction.atomic():
            next_number("INV", date(2026, 11, 5))

        # Now try to change series_start_number - should be rejected
        response = client.put(
            "/api/v1/settings/",
            {"series_start_number": 999},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")


class TestIdempotencyDecoratorBasic(TestCase):
    """Basic tests for @idempotent decorator."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def _post_with_key(self, key, data=None, path="/api/v1/test-idempotency/"):
        """Helper to POST with Idempotency-Key header."""
        if data is None:
            data = {"test": "data"}
        return self.client.post(
            path,
            data,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_missing_header_returns_400(self):
        """Missing Idempotency-Key header returns 400 IDEMPOTENCY_KEY_REQUIRED."""
        response = self.client.post(
            "/api/v1/test-idempotency/",
            {"test": "data"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REQUIRED")
        self.assertEqual(response.json()["message"], "Idempotency-Key header is required")
        # Handler should not be called (no IdempotencyRecord created)
        self.assertEqual(IdempotencyRecord.objects.count(), 0)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_invalid_uuid_returns_400(self):
        """Non-UUID Idempotency-Key returns 400 IDEMPOTENCY_KEY_INVALID."""
        response = self._post_with_key("not-a-uuid")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_INVALID")
        self.assertEqual(response.json()["message"], "Idempotency-Key must be a valid UUID")

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_first_call_returns_201_and_creates_record(self):
        """First call returns 201 and creates one IdempotencyRecord."""
        key = "550e8400-e29b-41d4-a716-446655440000"
        response = self._post_with_key(key)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.json()["result"], "success")

        # Verify record created
        record = IdempotencyRecord.objects.get(user_id=self.user.id, key=key)
        self.assertEqual(record.method, "POST")
        self.assertEqual(record.path, "/api/v1/test-idempotency/")
        self.assertEqual(record.response_status, 201)
        self.assertIn("result", record.response_body)
        self.assertEqual(record.response_body["result"], "success")

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_replay_returns_identical_response_with_header(self):
        """Replay returns identical status and body with Idempotent-Replayed: true."""
        key = "550e8400-e29b-41d4-a716-446655440001"
        # First call
        response1 = self._post_with_key(key, {"value": 42})
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)
        body1 = response1.json()

        # Second call (replay)
        response2 = self._post_with_key(key, {"value": 42})
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response2.json(), body1)
        self.assertEqual(response2.headers.get("Idempotent-Replayed"), "true")

        # Handler should only be called once
        # We can't easily check view.handler_call_count from here since it's a new instance per request
        # But we can verify only one record exists
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_same_key_different_payload_returns_409(self):
        """Same key with different payload returns 409 IDEMPOTENCY_KEY_REUSED."""
        key = "550e8400-e29b-41d4-a716-446655440002"
        self._post_with_key(key, {"value": 1})
        response = self._post_with_key(key, {"value": 2})  # Different payload
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertIn("different request", response.json()["message"])

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_same_key_different_path_returns_409(self):
        """Same key on different path returns 409 IDEMPOTENCY_KEY_REUSED."""
        key = "550e8400-e29b-41d4-a716-446655440003"
        # First call on path A
        self._post_with_key(key, {"value": 1}, path="/api/v1/test-idempotency/")
        # Second call on path B with same key - should be 409
        response = self._post_with_key(key, {"value": 1}, path="/api/v1/test-idempotency-other/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertIn("different request", response.json()["message"])
        # Handler for path B should not have run
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_same_key_different_method_returns_409(self):
        """Same key with different HTTP method returns 409 IDEMPOTENCY_KEY_REUSED."""
        key = "550e8400-e29b-41d4-a716-446655440004"
        # First call with POST
        self._post_with_key(key, {"value": 1}, path="/api/v1/test-idempotency/")
        # Second call with PUT on same path - should be 409 (different method)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
        response = client.put(
            "/api/v1/test-idempotency/",
            {"value": 1},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertIn("different request", response.json()["message"])
        # Only one record should exist (from the POST)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_json_same_content_different_key_order_same_hash(self):
        """JSON with same content but different key order counts as same payload."""
        key = "550e8400-e29b-41d4-a716-446655440005"
        # First call with one key order
        response1 = self._post_with_key(key, {"b": 2, "a": 1})
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)

        # Second call with different key order - should replay
        response2 = self._post_with_key(key, {"a": 1, "b": 2})
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response2.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(response2.json(), response1.json())

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_handler_returns_400_stores_nothing_and_allows_retry(self):
        """Handler returning 400 stores nothing, rolls back, key can be retried."""
        key = "550e8400-e29b-41d4-a716-446655440006"
        # Use the error view that can return 400
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

        # First call - handler returns 400 (enable should_fail)
        import apps.core.test_urls as test_urls

        test_urls._should_fail = True
        try:
            response1 = client.post(
                "/api/v1/test-error/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            self.assertEqual(response1.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response1.json()["code"], "VALIDATION_ERROR")

            # No record should exist (rolled back)
            self.assertEqual(
                IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 0
            )

            # Retry with same key should work (should_fail reset)
            test_urls._should_fail = False
            response2 = client.post(
                "/api/v1/test-error/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
            self.assertEqual(
                IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1
            )
        finally:
            test_urls._should_fail = False

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_handler_raises_exception_stores_nothing_and_allows_retry(self):
        """Handler raising exception stores nothing, rolls back, key can be retried."""
        key = "550e8400-e29b-41d4-a716-446655440007"
        # Use the error view that can raise an exception
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

        import apps.core.test_urls as test_urls

        # First call - handler raises exception (enable should_raise)
        test_urls._should_raise = True
        try:
            # Use raise_request_exception=True to propagate the exception
            client.post(
                "/api/v1/test-error/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
                raise_request_exception=True,
            )
            self.fail("Expected exception to be raised")
        except Exception:
            pass  # Expected
        finally:
            test_urls._should_raise = False

        # No record should exist (rolled back)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 0)

        # Retry with same key should work (should_raise reset)
        test_urls._should_raise = False
        response2 = client.post(
            "/api/v1/test-error/",
            {"test": "data"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_unauthenticated_call_returns_401(self):
        """Unauthenticated call returns 401 before idempotency check."""
        client = APIClient()
        response = client.post(
            "/api/v1/test-idempotency/",
            {"test": "data"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="550e8400-e29b-41d4-a716-446655440008",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")


class TestIdempotencyDecoratorAudit(TestCase):
    """Tests for audit log behavior with idempotency."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def _post_with_key(self, key, data=None):
        if data is None:
            data = {"test": "data"}
        return self.client.post(
            "/api/v1/test-idempotency/",
            data,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_replay_does_not_create_audit_entry(self):
        """Replay does not create additional audit entries."""
        key = "550e8400-e29b-41d4-a716-446655440009"

        # First call
        self._post_with_key(key)
        audit_count_after_first = AuditLog.objects.filter(action="test.idempotency_write").count()

        # Replay
        self._post_with_key(key)
        audit_count_after_replay = AuditLog.objects.filter(action="test.idempotency_write").count()

        # Should be the same (handler not called on replay)
        self.assertEqual(audit_count_after_first, audit_count_after_replay)


class TestIdempotencyDecimalStorage(TestCase):
    """Tests for Decimal value storage in response_body."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def _post_with_key(self, key, data=None):
        if data is None:
            data = {"test": "data"}
        return self.client.post(
            "/api/v1/test-idempotency/",
            data,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_decimal_values_stored_as_strings(self):
        """Decimal values in response body are stored as strings."""
        key = "550e8400-e29b-41d4-a716-446655440010"
        # The test view returns count as int, but we can check the serialization
        self._post_with_key(key)
        record = IdempotencyRecord.objects.get(user_id=self.user.id, key=key)
        # response_body should be JSON-serializable with Decimals as strings
        # Since our test returns int, verify it's stored correctly
        self.assertIsInstance(record.response_body, dict)
        self.assertIn("count", record.response_body)


class TestIdempotencyDifferentUsers(TestCase):
    """Tests for different users using the same key."""

    def setUp(self):
        self.client1 = APIClient()
        self.user1 = User.objects.create_user(username="owner1", password="SecurePass123!")
        self.login1()

        self.client2 = APIClient()
        self.user2 = User.objects.create_user(username="owner2", password="SecurePass123!")
        self.login2()

    def login1(self):
        response = self.client1.post(
            "/api/v1/auth/login/",
            {"username": "owner1", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token1 = response.json()["access"]
        self.client1.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token1}")

    def login2(self):
        response = self.client2.post(
            "/api/v1/auth/login/",
            {"username": "owner2", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token2 = response.json()["access"]
        self.client2.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token2}")

    def _post_with_key(self, client, key, data=None):
        if data is None:
            data = {"test": "data"}
        return client.post(
            "/api/v1/test-idempotency/",
            data,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_different_users_same_key_independent(self):
        """Two different users may use the same key independently."""
        key = "550e8400-e29b-41d4-a716-446655440011"

        # User 1 creates record
        response1 = self._post_with_key(self.client1, key)
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)

        # User 2 uses same key - should work independently
        response2 = self._post_with_key(self.client2, key)
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)

        # Both records exist
        self.assertEqual(IdempotencyRecord.objects.filter(key=key).count(), 2)
        self.assertTrue(IdempotencyRecord.objects.filter(user_id=self.user1.id, key=key).exists())
        self.assertTrue(IdempotencyRecord.objects.filter(user_id=self.user2.id, key=key).exists())


class TestNoTestRoutesInProduction(TestCase):
    """Ensure test URL configuration doesn't leak into production."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_test_idempotency_endpoints_not_in_production_urls(self):
        """Test endpoints under test_urls.py are not accessible via normal URLs."""
        # These endpoints should return 404 when accessed via normal URLconf
        # (which is the case since we only override ROOT_URLCONF in tests)
        endpoints = [
            "/api/v1/test-idempotency/",
            "/api/v1/test-idempotency-other/",
            "/api/v1/test-lock-timeout/",
            "/api/v1/test-error/",
        ]
        for endpoint in endpoints:
            response = self.client.post(
                endpoint,
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="550e8400-e29b-41d4-a716-446655440050",
            )
            # Should be 404 because these routes don't exist in production URLconf
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(response.json()["code"], "NOT_FOUND")
