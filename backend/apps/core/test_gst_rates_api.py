import pytest
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

pytestmark = pytest.mark.api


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
