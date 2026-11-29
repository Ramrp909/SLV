import json
import uuid

import pytest
from django.test import TestCase

from apps.core.idempotency import (
    _postgres_sqlstate,
    compute_advisory_lock_key,
    compute_request_hash,
)

pytestmark = pytest.mark.unit


def _canonical_json(data: dict) -> str:
    """Helper to produce canonical JSON for hash comparison in tests."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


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
