"""API tests for parties Customer endpoints."""

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.parties.models import Customer

LIST_URL = "/api/v1/customers/"


def _auth_client():
    client = APIClient()
    user = User.objects.create_user(username="owner", password="SecurePass123!")
    client.force_authenticate(user)
    return client


def _customer_payload(name="Rao Paints", phone="+91 98765 43210"):
    return {
        "name": name,
        "phone": phone,
        "alt_phone": "09876543211",
        "address": "123 Main Street",
        "city": "Pune",
        "state": "Maharashtra",
        "state_code": "27",
        "gstin": "27AAPFU0939R1ZB",
        "opening_balance": "500.00",
        "notes": "Test customer",
        "is_active": True,
    }


User = get_user_model()

pytestmark = pytest.mark.api


class TestCustomerAuthentication(TestCase):
    """401 without a token for every endpoint."""

    def setUp(self):
        self.client = APIClient()
        self.customer = Customer.objects.create(name="Juniper", phone="9876543210")

    def test_endpoints_require_authentication(self):
        cases = [
            ("GET", LIST_URL, None),
            ("POST", LIST_URL, {"name": "X", "phone": "9876543210"}),
            ("GET", f"/api/v1/customers/{self.customer.id}/", None),
            ("PUT", f"/api/v1/customers/{self.customer.id}/", {"name": "X"}),
            ("PATCH", f"/api/v1/customers/{self.customer.id}/", {"name": "X"}),
            ("DELETE", f"/api/v1/customers/{self.customer.id}/", None),
            ("POST", f"/api/v1/customers/{self.customer.id}/deactivate/", None),
            ("POST", f"/api/v1/customers/{self.customer.id}/activate/", None),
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


class TestCustomerCreate(TestCase):
    """POST /api/v1/customers/"""

    def setUp(self):
        self.client = _auth_client()

    def test_create_with_required_fields(self):
        response = self.client.post(
            LIST_URL, {"name": "Rao Paints", "phone": "9876543210"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["name"], "Rao Paints")
        self.assertEqual(data["phone"], "9876543210")
        self.assertEqual(data["opening_balance"], "0.00")
        self.assertTrue(data["is_active"])
        self.assertIsNone(data["gstin_state_code_warning"])
        self.assertIn("id", data)
        self.assertIn("created_at", data)

    def test_create_with_all_fields(self):
        response = self.client.post(LIST_URL, _customer_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        data = response.json()
        self.assertEqual(data["name"], "Rao Paints")
        self.assertEqual(data["phone"], "9876543210")
        self.assertEqual(data["alt_phone"], "9876543211")
        self.assertEqual(data["gstin"], "27AAPFU0939R1ZB")
        self.assertEqual(data["state_code"], "27")
        self.assertEqual(data["opening_balance"], "500.00")
        self.assertIsNone(data["gstin_state_code_warning"])

    def test_phone_normalised_on_create(self):
        response = self.client.post(
            LIST_URL, {"name": "Alpha", "phone": "+91 98765 43210"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.json()["phone"], "9876543210")

    def test_gstin_state_code_mismatch_is_warning_not_error(self):
        payload = _customer_payload(name="Gamma")
        payload["state_code"] = "06"  # GSTIN state code is 27
        response = self.client.post(LIST_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(
            response.json()["gstin_state_code_warning"],
            "GSTIN state code does not match the selected state code.",
        )

    def test_invalid_phone_rejected(self):
        response = self.client.post(LIST_URL, {"name": "Beta", "phone": "123"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("phone", response.json()["fields"])

    def test_invalid_gstin_rejected(self):
        response = self.client.post(
            LIST_URL, {"name": "Beta", "phone": "9876543210", "gstin": "INVALID"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("gstin", response.json()["fields"])

    def test_negative_opening_balance_rejected(self):
        response = self.client.post(
            LIST_URL,
            {"name": "Beta", "phone": "9876543210", "opening_balance": "-10.00"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("opening_balance", response.json()["fields"])

    def test_missing_name_rejected(self):
        response = self.client.post(LIST_URL, {"phone": "9876543210"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "VALIDATION_ERROR")
        self.assertIn("name", response.json()["fields"])

    def test_create_writes_customer_created_audit_entry(self):
        before = AuditLog.objects.filter(action="customer.created").count()
        response = self.client.post(LIST_URL, _customer_payload(name="Delta"), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(AuditLog.objects.filter(action="customer.created").count(), before + 1)
        entry = AuditLog.objects.filter(action="customer.created").order_by("-id").first()
        self.assertEqual(entry.entity_type, "Customer")
        self.assertEqual(entry.entity_id, str(response.json()["id"]))
        self.assertEqual(entry.after_json["name"], "Delta")


class TestCustomerList(TestCase):
    """GET /api/v1/customers/ - filters, search, ordering, pagination."""

    def setUp(self):
        self.client = _auth_client()
        Customer.objects.create(name="Alpha Paints", phone="9876543210", is_active=True)
        Customer.objects.create(name="beta traders", phone="9876543211", is_active=False)
        Customer.objects.create(
            name="Gamma Co", phone="9876543212", gstin="27AAPFU0939R1ZB", is_active=True
        )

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

    def test_search_alt_phone(self):
        self.assertEqual(self.client.get(LIST_URL, {"search": "9876543211"}).json()["count"], 1)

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


class TestCustomerDetail(TestCase):
    """GET/PUT/PATCH/DELETE /api/v1/customers/{id}/"""

    def setUp(self):
        self.client = _auth_client()
        self.customer = Customer.objects.create(
            name="Delta Corp", phone="9999999999", city="Pune", state="MH", state_code="MH"
        )

    def test_get_detail(self):
        response = self.client.get(f"/api/v1/customers/{self.customer.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["name"], "Delta Corp")

    def test_put_update(self):
        response = self.client.put(
            f"/api/v1/customers/{self.customer.id}/",
            _customer_payload(name="Delta Corp"),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["phone"], "9876543210")
        self.assertEqual(response.json()["city"], "Pune")

    def test_patch_partial_update(self):
        response = self.client.patch(
            f"/api/v1/customers/{self.customer.id}/",
            {"city": "Mumbai", "notes": "updated"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["city"], "Mumbai")
        self.assertEqual(response.json()["notes"], "updated")
        self.assertEqual(response.json()["name"], "Delta Corp")

    def test_patch_no_changes_writes_no_audit_entry(self):
        audit_before = AuditLog.objects.count()
        response = self.client.patch(f"/api/v1/customers/{self.customer.id}/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(AuditLog.objects.count(), audit_before)

    def test_get_detail_not_found(self):
        response = self.client.get("/api/v1/customers/999999/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_put_update_not_found(self):
        response = self.client.put(
            "/api/v1/customers/999999/", _customer_payload(name="X"), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_patch_update_not_found(self):
        response = self.client.patch("/api/v1/customers/999999/", {"name": "X"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "NOT_FOUND")

    def test_delete_not_allowed(self):
        response = self.client.delete(f"/api/v1/customers/{self.customer.id}/")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(response.json()["code"], "METHOD_NOT_ALLOWED")
        self.assertTrue(Customer.objects.filter(pk=self.customer.id).exists())


class TestCustomerDeactivateActivate(TestCase):
    """POST /api/v1/customers/{id}/deactivate/ and /activate/"""

    def setUp(self):
        self.client = _auth_client()
        self.customer = Customer.objects.create(name="Echo Ltd", phone="9876543210", is_active=True)

    def test_deactivate(self):
        response = self.client.post(f"/api/v1/customers/{self.customer.id}/deactivate/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.json()["is_active"])
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_active)

    def test_repeat_deactivate_returns_current_state_without_error(self):
        self.client.post(f"/api/v1/customers/{self.customer.id}/deactivate/")
        count_after_first = AuditLog.objects.filter(action="customer.deactivated").count()
        response2 = self.client.post(f"/api/v1/customers/{self.customer.id}/deactivate/")
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        self.assertFalse(response2.json()["is_active"])
        count_after_second = AuditLog.objects.filter(action="customer.deactivated").count()
        self.assertEqual(count_after_second, count_after_first)

    def test_deactivate_writes_customer_deactivated_audit_entry(self):
        before = AuditLog.objects.filter(action="customer.deactivated").count()
        self.client.post(f"/api/v1/customers/{self.customer.id}/deactivate/")
        self.assertEqual(AuditLog.objects.filter(action="customer.deactivated").count(), before + 1)
        entry = AuditLog.objects.filter(action="customer.deactivated").order_by("-id").first()
        self.assertEqual(entry.before_json, {"is_active": True})
        self.assertEqual(entry.after_json, {"is_active": False})

    def test_activate(self):
        self.client.post(f"/api/v1/customers/{self.customer.id}/deactivate/")
        response = self.client.post(f"/api/v1/customers/{self.customer.id}/activate/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.json()["is_active"])

    def test_not_found(self):
        response = self.client.post("/api/v1/customers/999999/deactivate/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_activate_not_found(self):
        response = self.client.post("/api/v1/customers/999999/activate/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
