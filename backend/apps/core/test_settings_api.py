import pytest
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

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
