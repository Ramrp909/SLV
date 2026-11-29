import pytest
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

from apps.core.models import AuditLog

pytestmark = pytest.mark.api


class TestAuditLogAPI(TestCase):
    """Tests for /api/v1/audit-log/ endpoint."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.login()

        # Clear any existing audit entries using TRUNCATE (allowed by trigger)
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE TABLE core_auditlog RESTART IDENTITY CASCADE")

        # Create test entries
        now = timezone.now()
        AuditLog.objects.create(
            action="auth.login",
            entity_type="User",
            entity_id="1",
            summary="User logged in",
            timestamp=now,
            ip_address="127.0.0.1",
            actor_id=1,
            actor_username="owner",
        )
        AuditLog.objects.create(
            action="settings.updated",
            entity_type="AppSettings",
            entity_id="1",
            summary="Settings updated",
            timestamp=now,
            ip_address="127.0.0.1",
            actor_id=1,
            actor_username="owner",
        )
        AuditLog.objects.create(
            action="gst_rate.created",
            entity_type="GstRate",
            entity_id="2",
            summary="GST rate created",
            timestamp=now,
            ip_address="127.0.0.1",
            actor_id=1,
            actor_username="owner",
        )

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_get_audit_log_requires_auth(self):
        """Test that audit log endpoint requires authentication."""
        client = APIClient()
        response = client.get("/api/v1/audit-log/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()["code"], "AUTHENTICATION_FAILED")

    def test_get_audit_log_returns_paginated(self):
        """Test that audit log returns paginated results."""
        response = self.client.get("/api/v1/audit-log/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 3)

    def test_get_audit_log_newest_first(self):
        """Test that results are ordered newest first."""
        response = self.client.get("/api/v1/audit-log/")
        data = response.json()
        # All have same timestamp, but should be ordered by -timestamp, -id
        # Just verify ordering is consistent
        self.assertEqual(data["results"][0]["action"], "gst_rate.created")

    def test_filter_by_action(self):
        """Test filtering by action."""
        response = self.client.get("/api/v1/audit-log/?action=auth.login")
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["action"], "auth.login")

    def test_filter_by_entity_type(self):
        """Test filtering by entity_type."""
        response = self.client.get("/api/v1/audit-log/?entity_type=AppSettings")
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["entity_type"], "AppSettings")

    def test_filter_by_entity_id(self):
        """Test filtering by entity_id."""
        response = self.client.get("/api/v1/audit-log/?entity_id=2")
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["entity_id"], "2")

    def test_filter_by_date_from(self):
        """Test filtering by date_from."""
        from_date = (timezone.now().date()).isoformat()
        response = self.client.get(f"/api/v1/audit-log/?date_from={from_date}")
        data = response.json()
        self.assertEqual(len(data["results"]), 3)

    def test_filter_by_date_to(self):
        """Test filtering by date_to."""
        to_date = (timezone.now().date()).isoformat()
        response = self.client.get(f"/api/v1/audit-log/?date_to={to_date}")
        data = response.json()
        self.assertEqual(len(data["results"]), 3)

    def test_search_on_summary(self):
        """Test search on summary field."""
        response = self.client.get("/api/v1/audit-log/?search=logged")
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertIn("logged", data["results"][0]["summary"].lower())

    def test_post_returns_405(self):
        """Test that POST returns 405."""
        response = self.client.post("/api/v1/audit-log/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    def test_put_returns_405(self):
        """Test that PUT returns 405."""
        response = self.client.put("/api/v1/audit-log/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    def test_patch_returns_405(self):
        """Test that PATCH returns 405."""
        response = self.client.patch("/api/v1/audit-log/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")

    def test_delete_returns_405(self):
        """Test that DELETE returns 405."""
        response = self.client.delete("/api/v1/audit-log/")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")


class TestWiredActions(TestCase):
    """Tests that wired actions create audit entries."""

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

    def test_login_success_creates_audit(self):
        """Test that successful login creates audit entry."""
        # Login already happened in setUp, check audit log
        entries = AuditLog.objects.filter(action="auth.login")
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.action, "auth.login")
        self.assertEqual(entry.entity_type, "User")
        self.assertEqual(entry.actor_username, "owner")

    def test_login_failed_creates_audit(self):
        """Test that failed login creates audit entry (without password)."""
        client = APIClient()
        client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "WrongPass123!"},
            format="json",
        )
        entries = AuditLog.objects.filter(action="auth.login_failed")
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.action, "auth.login_failed")
        self.assertEqual(entry.entity_type, "User")
        self.assertEqual(entry.entity_id, "owner")  # username attempted
        # Ensure password is not in summary or before/after
        self.assertNotIn("WrongPass123", entry.summary)
        self.assertIsNone(entry.before_json)
        self.assertIsNone(entry.after_json)

    def test_logout_creates_audit(self):
        """Test that logout creates audit entry."""
        client = APIClient()
        response = client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        access = response.json()["access"]
        refresh = response.cookies.get("refresh_token").value
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        client.cookies["refresh_token"] = refresh

        client.post("/api/v1/auth/logout/", format="json")

        entries = AuditLog.objects.filter(action="auth.logout")
        self.assertEqual(entries.count(), 1)

    def test_change_password_creates_audit(self):
        """Test that password change creates audit entry."""
        self.client.post(
            "/api/v1/auth/change-password/",
            {"old_password": "SecurePass123!", "new_password": "NewSecurePass456!"},
            format="json",
        )
        entries = AuditLog.objects.filter(action="auth.password_changed")
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.action, "auth.password_changed")
        # Ensure passwords are redacted
        if entry.before_json:
            for v in entry.before_json.values():
                if isinstance(v, str):
                    self.assertNotEqual(v, "SecurePass123!")
                    self.assertNotEqual(v, "NewSecurePass456!")

    def test_settings_update_creates_audit(self):
        """Test that settings update creates audit entry with before/after."""
        self.client.put(
            "/api/v1/settings/",
            {"shop_name": "New Shop Name", "commission_default_percent": "15.00"},
            format="json",
        )
        entries = AuditLog.objects.filter(action="settings.updated")
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.action, "settings.updated")
        self.assertIsNotNone(entry.before_json)
        self.assertIsNotNone(entry.after_json)
        self.assertEqual(entry.after_json.get("shop_name"), "New Shop Name")

    def test_gst_rate_create_creates_audit(self):
        """Test that GST rate creation creates audit entry."""
        self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "18.00", "label": "Standard"},
            format="json",
        )
        entries = AuditLog.objects.filter(action="gst_rate.created")
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.action, "gst_rate.created")
        self.assertEqual(entry.entity_type, "GstRate")

    def test_gst_rate_update_creates_audit(self):
        """Test that GST rate update creates audit entry."""
        # First create
        create_resp = self.client.post(
            "/api/v1/settings/gst-rates/",
            {"rate": "12.00", "label": "Low"},
            format="json",
        )
        rate_id = create_resp.json()["id"]

        # Count audit entries before update
        before_count = AuditLog.objects.filter(action="gst_rate.updated").count()

        # Now update
        self.client.put(
            f"/api/v1/settings/gst-rates/{rate_id}/",
            {"label": "Low Rate", "is_active": False},
            format="json",
        )
        after_count = AuditLog.objects.filter(action="gst_rate.updated").count()
        self.assertEqual(after_count - before_count, 1)
        entry = AuditLog.objects.filter(action="gst_rate.updated").first()
        self.assertEqual(entry.action, "gst_rate.updated")
        self.assertEqual(entry.entity_id, str(rate_id))
