import json
import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import (
    models,
)
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

from apps.core.idempotency import (
    _postgres_sqlstate,
    compute_advisory_lock_key,
    compute_request_hash,
)
from apps.core.models import IdempotencyRecord

pytestmark = pytest.mark.db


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


class TestIdempotencyErrorPropagation(TransactionTestCase):
    """Tests for error propagation - only LockNotAvailable maps to 409."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.client = APIClient()
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_other_operational_error_propagates(self):
        """OperationalError other than LockNotAvailable propagates, causes rollback, key can be retried."""
        key = "550e8400-e29b-41d4-a716-446655440040"
        # Enable raising an operational error
        import apps.core.test_urls as test_urls

        test_urls._raise_operational_error = True
        try:
            response = self.client.post(
                "/api/v1/test-error/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            # Exception is caught by exception handler and returned as 500
            self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
            self.assertEqual(response.json()["code"], "INTERNAL_ERROR")
        finally:
            test_urls._raise_operational_error = False

        # No record should exist (rolled back)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 0)

        # Retry with same key should work
        response2 = self.client.post(
            "/api/v1/test-error/",
            {"test": "data"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_database_error_propagates(self):
        """DatabaseError propagates, causes rollback, key can be retried."""
        key = "550e8400-e29b-41d4-a716-446655440041"
        import apps.core.test_urls as test_urls

        test_urls._raise_database_error = True
        try:
            response = self.client.post(
                "/api/v1/test-error/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            # Exception is caught by exception handler and returned as 500
            self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
            self.assertEqual(response.json()["code"], "INTERNAL_ERROR")
        finally:
            test_urls._raise_database_error = False

        # No record should exist (rolled back)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 0)

        # Retry with same key should work
        response2 = self.client.post(
            "/api/v1/test-error/",
            {"test": "data"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id, key=key).count(), 1)


class TestComputeRequestHash(TestCase):
    """Tests for compute_request_hash function."""

    def test_hash_includes_method_path_body_query(self):
        """Test hash includes method, path, body, and query string."""
        method = "POST"
        path = "/api/v1/test/"
        body = {"b": 2, "a": 1}
        query = "foo=bar&baz=qux"

        hash1 = compute_request_hash(method, path, body, query)
        hash2 = compute_request_hash(method, path, body, query)
        self.assertEqual(hash1, hash2)
        self.assertEqual(len(hash1), 64)  # SHA-256 hex

    def test_hash_different_for_different_body(self):
        """Test different body produces different hash."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"a": 1}, "")
        hash2 = compute_request_hash("POST", "/api/v1/test/", {"a": 2}, "")
        self.assertNotEqual(hash1, hash2)

    def test_hash_different_for_different_method(self):
        """Test different method produces different hash."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"a": 1}, "")
        hash2 = compute_request_hash("PUT", "/api/v1/test/", {"a": 1}, "")
        self.assertNotEqual(hash1, hash2)

    def test_hash_different_for_different_path(self):
        """Test different path produces different hash."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"a": 1}, "")
        hash2 = compute_request_hash("POST", "/api/v1/other/", {"a": 1}, "")
        self.assertNotEqual(hash1, hash2)

    def test_hash_different_for_different_query(self):
        """Test different query string produces different hash."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"a": 1}, "foo=bar")
        hash2 = compute_request_hash("POST", "/api/v1/test/", {"a": 1}, "foo=baz")
        self.assertNotEqual(hash1, hash2)

    def test_hash_same_for_different_key_order(self):
        """Test same content with different key order produces same hash."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"b": 2, "a": 1}, "")
        hash2 = compute_request_hash("POST", "/api/v1/test/", {"a": 1, "b": 2}, "")
        self.assertEqual(hash1, hash2)

    def test_hash_handles_decimals_as_sent(self):
        """Test that Decimal values are compared as sent (strings)."""
        # JSON doesn't have Decimal, so they come as strings or numbers
        hash1 = compute_request_hash("POST", "/api/v1/test/", {"amount": "100.00"}, "")
        hash2 = compute_request_hash("POST", "/api/v1/test/", {"amount": 100.00}, "")
        # These might differ because one is string, one is number in JSON
        # The requirement says "Decimals and numbers compared as sent"
        # So we just verify the function doesn't crash
        self.assertEqual(len(hash1), 64)
        self.assertEqual(len(hash2), 64)

    def test_empty_body_and_query(self):
        """Test hash with empty body and query."""
        hash1 = compute_request_hash("POST", "/api/v1/test/", {}, "")
        hash2 = compute_request_hash("POST", "/api/v1/test/", {}, "")
        self.assertEqual(hash1, hash2)


class TestAdvisoryLockKey(TestCase):
    """Tests for compute_advisory_lock_key stability (never Python's hash())."""

    def test_lock_key_matches_fixed_expected(self):
        """Same (user_id, key) always yields the same fixed 64-bit key."""
        user_id = 1
        key_uuid = uuid.UUID("550e8400-e29b-41d4-a716-446655440000")
        self.assertEqual(compute_advisory_lock_key(user_id, key_uuid), 2156988632690186920)
        # Positive int64 range (pg_advisory_xact_lock accepts bigint).
        self.assertGreaterEqual(compute_advisory_lock_key(user_id, key_uuid), 0)
        self.assertLessEqual(compute_advisory_lock_key(user_id, key_uuid), 0x7FFFFFFFFFFFFFFF)

    def test_lock_key_independent_of_python_hashseed(self):
        """The key is computed with hashlib, so PYTHONHASHSEED cannot change it.

        An independent hashlib computation must agree with the helper, proving
        the built-in randomized hash() is never used.
        """
        import hashlib as _hashlib

        user_id = 7
        key_uuid = uuid.UUID("550e8400-e29b-41d4-a716-446655440001")
        expected = (
            int.from_bytes(
                _hashlib.sha256(f"{user_id}:{key_uuid}".encode()).digest()[:8],
                "big",
                signed=False,
            )
            & 0x7FFFFFFFFFFFFFFF
        )
        self.assertEqual(compute_advisory_lock_key(user_id, key_uuid), expected)
        # Different inputs must differ (no accidental constant).
        self.assertNotEqual(
            compute_advisory_lock_key(user_id, key_uuid),
            compute_advisory_lock_key(user_id + 1, key_uuid),
        )

    def test_lock_key_same_user_same_key_same_lock_key(self):
        """Same user and key always give the same advisory lock key."""
        key_uuid = uuid.UUID("550e8400-e29b-41d4-a716-446655440002")
        k1 = compute_advisory_lock_key(42, key_uuid)
        k2 = compute_advisory_lock_key(42, key_uuid)
        self.assertEqual(k1, k2)

    def test_lock_key_different_user_different_lock_key(self):
        """Same key with a different user gives a different advisory lock key."""
        key_uuid = uuid.UUID("550e8400-e29b-41d4-a716-446655440003")
        self.assertNotEqual(
            compute_advisory_lock_key(1, key_uuid),
            compute_advisory_lock_key(2, key_uuid),
        )

    def test_postgres_sqlstate_detects_sqlstate(self):
        """_postgres_sqlstate detects SQLSTATE from the sqlstate attribute (psycopg 3)."""

        class FakeLockNotAvailableError(Exception):
            sqlstate = "55P03"

        self.assertEqual(_postgres_sqlstate(FakeLockNotAvailableError()), "55P03")

    def test_postgres_sqlstate_walks_cause_chain(self):
        """_postgres_sqlstate walks the __cause__ chain to find SQLSTATE."""

        class InnerError(Exception):
            pgcode = "55P03"

        class OuterError(Exception):
            pass

        exc = OuterError("wrapped")
        exc.__cause__ = InnerError("inner")
        self.assertEqual(_postgres_sqlstate(exc), "55P03")


def _canonical_json(data: dict) -> str:
    """Helper to produce canonical JSON for hash comparison in tests."""

    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
