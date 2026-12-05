"""API tests for parties Broker endpoints."""

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.core.models import AppSettings, AuditLog
from apps.parties.models import Broker

LIST_URL = "/api/v1/brokers/"


def _auth_client():
    client = APIClient()
    user = User.objects.create_user(username="owner", password="SecurePass123!")
    client.force_authenticate(user)
    return client


def _broker_payload(name="Rao Broking", phone="+91 98765 43210"):
    return {
        "name": name,
        "phone": phone,
        "address": "123 Main Street",
        "default_commission_percent": "10.00",
        "joined_on": "2026-01-15",
        "notes": "Test broker",
        "is_active": True,
    }


User = get_user_model()

pytestmark = pytest.mark.api


class TestBrokerAuthentication(TestCase):
    """401 without a token for every endpoint."""

    def setUp(self):
        self.client = APIClient()
        self.broker = Broker.objects.create(name="Juniper", phone="9876543210")

    def test_endpoints_require_authentication(self):
        cases = [
            ("GET", LIST_URL, None),
            ("POST", LIST_URL, {"name": "X", "phone": "9876543210"}),
            ("GET", f"/api/v1/brokers/{self.broker.id}/", None),
            ("PUT", f"/api/v1/brokers/{self.broker.id}/", {"name": "X"}),
            ("PATCH", f"/api/v1/brokers/{self.broker.id}/", {"name": "X"}),
            ("DELETE", f"/api/v1/brokers/{self.broker.id}/", None),
            ("POST", f"/api/v1/brokers/{self.broker.id}/deactivate/", None),
            ("POST", f"/api/v1/brokers/{self.broker.id}/activate/", None),
        ]
        for method, url, payload in cases:
            response = (
                getattr(self.client, method.lower())(url, payload, format="json")
                if payload
                else getattr(self.client, method.lower())(url)
            )
            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
                f"{method} {url} returned {response.status_code}",
            )


class TestBrokerCreate(TestCase):
    """POST /api/v1/brokers/"""

    def setUp(self):
        self.client = _auth_client()

    def test_create_with_required_fields(self):
        response = self.client.post(
            LIST_URL, {"name": "Rao Broking", "phone": "9876543210"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["name"], "Rao Broking")
        self.assertEqual(data["phone"], "9876543210")
        self.assertEqual(data["default_commission_percent"], "10.00")
        self.assertTrue(data["is_active"])
        self.assertIsNone(data["joined_on"])
        self.assertIn("id", data)
        self.assertIn("created_at", data)

    def test_create_with_all_fields(self):
        response = self.client.post(LIST_URL, _broker_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["name"], "Rao Broking")
        self.assertEqual(data["phone"], "9876543210")
        self.assertEqual(data["address"], "123 Main Street")
        self.assertEqual(data["default_commission_percent"], "10.00")
        self.assertEqual(data["joined_on"], "2026-01-15")
        self.assertEqual(data["notes"], "Test broker")
        self.assertTrue(data["is_active"])

    def test_phone_normalised_on_create(self):
        response = self.client.post(
            LIST_URL, {"name": "Alpha", "phone": "+91 98765 43210"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.json()["phone"], "9876543210")

    def test_commission_percent_below_zero_rejected(self):
        response = self.client.post(
            LIST_URL,
            {"name": "Beta", "phone": "9876543210", "default_commission_percent": "-1.00"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("default_commission_percent", response.json()["fields"])

    def test_commission_percent_above_hundred_rejected(self):
        response = self.client.post(
            LIST_URL,
            {
                "name": "Beta",
                "phone": "9876543210",
                "default_commission_percent": "101.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("default_commission_percent", response.json()["fields"])

    def test_invalid_phone_rejected(self):
        response = self.client.post(LIST_URL, {"name": "Beta", "phone": "123"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("phone", response.json()["fields"])

    def test_missing_name_rejected(self):
        response = self.client.post(LIST_URL, {"phone": "9876543210"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("name", response.json()["fields"])

    def test_create_writes_broker_created_audit_entry(self):
        before = AuditLog.objects.filter(action="broker.created").count()
        response = self.client.post(LIST_URL, _broker_payload(name="Delta"), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(AuditLog.objects.filter(action="broker.created").count(), before + 1)
        entry = AuditLog.objects.filter(action="broker.created").order_by("-id").first()
        self.assertEqual(entry.entity_type, "Broker")
        self.assertEqual(entry.entity_id, str(response.json()["id"]))
        self.assertEqual(entry.after_json["name"], "Delta")

    def test_create_default_commission_percent_omitted_uses_app_settings(self):
        settings = AppSettings.objects.get_or_create(pk=1)[0]
        settings.commission_default_percent = "7.50"
        settings.save()
        payload = _broker_payload(name="Omitted")
        del payload["default_commission_percent"]
        response = self.client.post(LIST_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.json()["default_commission_percent"], "7.50")

    def test_create_default_commission_percent_null_uses_app_settings(self):
        settings = AppSettings.objects.get_or_create(pk=1)[0]
        settings.commission_default_percent = "7.50"
        settings.save()
        payload = _broker_payload(name="Null")
        payload["default_commission_percent"] = None
        response = self.client.post(LIST_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.json()["default_commission_percent"], "7.50")


class TestBrokerList(TestCase):
    """GET /api/v1/brokers/ - filters, search, ordering, pagination."""

    def setUp(self):
        self.client = _auth_client()
        Broker.objects.create(name="Alpha Brokers", phone="9876543210", is_active=True)
        Broker.objects.create(name="beta traders", phone="9876543211", is_active=False)
        Broker.objects.create(name="Gamma Co", phone="9876543212", is_active=True)

    def test_list_default_ordering_by_name(self):
        response = self.client.get(LIST_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["count"], 3)
        names = [item["name"] for item in data["results"]]
        self.assertEqual(names, sorted(names, key=str.lower))

    def test_is_active_filter(self):
        self.assertEqual(self.client.get(LIST_URL, {"is_active": "true"}).json()["count"], 2)
        self.assertEqual(self.client.get(LIST_URL, {"is_active": "false"}).json()["count"], 1)

    def test_search_name_phone(self):
        self.assertEqual(self.client.get(LIST_URL, {"search": "gamma"}).json()["count"], 1)
        self.assertEqual(self.client.get(LIST_URL, {"search": "9876543211"}).json()["count"], 1)
        self.assertEqual(self.client.get(LIST_URL, {"search": "nonexistent"}).json()["count"], 0)

    def test_invalid_is_active_filter(self):
        response = self.client.get(LIST_URL, {"is_active": "maybe"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("is_active", response.json()["fields"])

    def test_invalid_ordering(self):
        response = self.client.get(LIST_URL, {"ordering": "bogus"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("ordering", response.json()["fields"])

    def test_empty_ordering_defaults_to_name(self):
        response = self.client.get(LIST_URL, {"ordering": ""})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        names = [item["name"] for item in data["results"]]
        self.assertEqual(names, sorted(names, key=str.lower))

    def test_pagination(self):
        response = self.client.get(LIST_URL, {"page_size": 2, "page": 1})
        data = response.json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(len(data["results"]), 2)
        self.assertIsNotNone(data["next"])
        response = self.client.get(LIST_URL, {"page": 2, "page_size": 2})
        self.assertEqual(len(response.json()["results"]), 1)
        self.assertIsNone(response.json()["next"])


class TestBrokerDetail(TestCase):
    """GET/PUT/PATCH/DELETE /api/v1/brokers/{id}/"""

    def setUp(self):
        self.client = _auth_client()
        self.broker = Broker.objects.create(name="Delta Corp", phone="9999999999", address="Pune")

    def test_get_detail(self):
        response = self.client.get(f"/api/v1/brokers/{self.broker.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["name"], "Delta Corp")

    def test_put_update(self):
        response = self.client.put(
            f"/api/v1/brokers/{self.broker.id}/",
            _broker_payload(name="Delta Corp"),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["phone"], "9876543210")
        self.assertEqual(response.json()["address"], "123 Main Street")

    def test_patch_partial_update(self):
        response = self.client.patch(
            f"/api/v1/brokers/{self.broker.id}/",
            {"address": "Mumbai", "notes": "updated"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["address"], "Mumbai")
        self.assertEqual(response.json()["notes"], "updated")
        self.assertEqual(response.json()["name"], "Delta Corp")

    def test_patch_no_changes_writes_no_audit_entry(self):
        audit_before = AuditLog.objects.count()
        response = self.client.patch(f"/api/v1/brokers/{self.broker.id}/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(AuditLog.objects.count(), audit_before)

    def test_get_detail_not_found(self):
        response = self.client.get("/api/v1/brokers/999999/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_put_update_not_found(self):
        response = self.client.put(
            "/api/v1/brokers/999999/", _broker_payload(name="X"), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_patch_update_not_found(self):
        response = self.client.patch("/api/v1/brokers/999999/", {"name": "X"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_delete_not_allowed(self):
        response = self.client.delete(f"/api/v1/brokers/{self.broker.id}/")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")
        self.assertTrue(Broker.objects.filter(pk=self.broker.id).exists())

    def test_patch_default_commission_percent_null_rejected(self):
        response = self.client.patch(
            f"/api/v1/brokers/{self.broker.id}/",
            {"default_commission_percent": None},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("default_commission_percent", response.json()["fields"])

    def test_put_default_commission_percent_null_rejected(self):
        response = self.client.put(
            f"/api/v1/brokers/{self.broker.id}/",
            _broker_payload(name="Updated"),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Now explicitly set null on the same broker via PUT
        payload = _broker_payload(name="Updated")
        payload["default_commission_percent"] = None
        response = self.client.put(f"/api/v1/brokers/{self.broker.id}/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("default_commission_percent", response.json()["fields"])


class TestBrokerDeactivateActivate(TestCase):
    """POST /api/v1/brokers/{id}/deactivate/ and /activate/"""

    def setUp(self):
        self.client = _auth_client()
        self.broker = Broker.objects.create(name="Echo Ltd", phone="9876543210", is_active=True)

    def test_deactivate(self):
        response = self.client.post(f"/api/v1/brokers/{self.broker.id}/deactivate/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.json()["is_active"])
        self.broker.refresh_from_db()
        self.assertFalse(self.broker.is_active)

    def test_repeat_deactivate_returns_current_state_without_error(self):
        self.client.post(f"/api/v1/brokers/{self.broker.id}/deactivate/")
        count_after_first = AuditLog.objects.filter(action="broker.deactivated").count()
        response2 = self.client.post(f"/api/v1/brokers/{self.broker.id}/deactivate/")
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        self.assertFalse(response2.json()["is_active"])
        count_after_second = AuditLog.objects.filter(action="broker.deactivated").count()
        self.assertEqual(count_after_second, count_after_first)

    def test_deactivate_writes_broker_deactivated_audit_entry(self):
        before = AuditLog.objects.filter(action="broker.deactivated").count()
        self.client.post(f"/api/v1/brokers/{self.broker.id}/deactivate/")
        self.assertEqual(AuditLog.objects.filter(action="broker.deactivated").count(), before + 1)
        entry = AuditLog.objects.filter(action="broker.deactivated").order_by("-id").first()
        self.assertEqual(entry.before_json, {"is_active": True})
        self.assertEqual(entry.after_json, {"is_active": False})

    def test_activate(self):
        self.client.post(f"/api/v1/brokers/{self.broker.id}/deactivate/")
        response = self.client.post(f"/api/v1/brokers/{self.broker.id}/activate/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.json()["is_active"])

    def test_not_found(self):
        response = self.client.post("/api/v1/brokers/999999/deactivate/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_activate_not_found(self):
        response = self.client.post("/api/v1/brokers/999999/activate/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
