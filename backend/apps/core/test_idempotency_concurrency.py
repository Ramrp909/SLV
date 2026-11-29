import time
from threading import Thread

import pytest
from django.db import (
    connection,
)
from django.test import TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_core import User

from apps.core.models import IdempotencyRecord

pytestmark = pytest.mark.concurrency


class TestIdempotencyConcurrency(TransactionTestCase):
    """Concurrency tests for idempotency mechanism."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.key = "550e8400-e29b-41d4-a716-446655440020"
        # Get JWT token for authentication
        self.client = APIClient()
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]

    def _make_request(self, results, errors, key, wait=0.5):
        """Make a request in a separate thread with its own connection."""
        try:
            connection.close_if_unusable_or_obsolete()
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
            response = client.post(
                "/api/v1/test-idempotency/",
                {"test": "data"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            if response.status_code >= 500:
                # DEBUG: Thread got 500 response
                pass
            results.append(
                (response.status_code, response.json(), response.headers.get("Idempotent-Replayed"))
            )
        except Exception as e:
            errors.append(e)
        finally:
            connection.close()

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_concurrency_same_key_handler_executed_once(self):
        """5 threads with same key: handler executed exactly once, one business row, same response."""
        results = []
        errors = []
        threads = [
            Thread(target=self._make_request, args=(results, errors, self.key, 0.5))
            for _ in range(5)
        ]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 5)

        # All should succeed
        for status_code, _body, _replayed in results:
            self.assertEqual(status_code, status.HTTP_201_CREATED)
            self.assertEqual(_body["result"], "success")

        # Exactly one should have replayed=false (first), rest replayed=true
        replayed_count = sum(1 for _, _, r in results if r == "true")
        not_replayed_count = sum(1 for _, _, r in results if r != "true")
        self.assertEqual(not_replayed_count, 1)
        self.assertEqual(replayed_count, 4)

        # Only one IdempotencyRecord created
        self.assertEqual(
            IdempotencyRecord.objects.filter(user_id=self.user.id, key=self.key).count(), 1
        )

        # Only one business write (AuditLog entry)
        from apps.core.models import AuditLog

        self.assertEqual(AuditLog.objects.filter(action="test.idempotency_write").count(), 1)

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_concurrency_different_keys_handler_executed_for_each(self):
        """5 threads with different keys: handler executed 5 times."""
        results = []
        errors = []
        keys = [f"550e8400-e29b-41d4-a716-4466554400{i:02d}" for i in range(21, 26)]

        threads = [
            Thread(target=self._make_request, args=(results, errors, key, 0.1)) for key in keys
        ]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 5)

        # All should succeed
        for status_code, _body, _replayed in results:
            self.assertEqual(status_code, status.HTTP_201_CREATED)

        # None should be replayed (all different keys)
        replayed_count = sum(1 for _, _, r in results if r == "true")
        self.assertEqual(replayed_count, 0)

        # 5 IdempotencyRecords created
        self.assertEqual(IdempotencyRecord.objects.filter(user_id=self.user.id).count(), 5)

        # 5 business writes
        from apps.core.models import AuditLog

        self.assertEqual(AuditLog.objects.filter(action="test.idempotency_write").count(), 5)


class TestIdempotencyLockTimeout(TransactionTestCase):
    """Tests for lock timeout behavior."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.key = "550e8400-e29b-41d4-a716-446655440030"
        self.client = APIClient()
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "owner", "password": "SecurePass123!"},
            format="json",
        )
        self.access_token = response.json()["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    @override_settings(ROOT_URLCONF="apps.core.test_urls", IDEMPOTENCY_LOCK_TIMEOUT_MS=300)
    def test_lock_timeout_returns_409_with_retry_after(self):
        """Lock timeout returns 409 IDEMPOTENCY_IN_PROGRESS with Retry-After: 2.

        Deterministic version (no sleeps for ordering):
        * Thread A (holder) enters the handler and sets _lock_started, then waits
          on _lock_release. The advisory lock is held for the whole transaction.
        * Thread B (waiter) starts only after _lock_started, blocks on the same
          key and, with a small lock_timeout, must return
          409 IDEMPOTENCY_IN_PROGRESS with Retry-After: 2 without running the
          handler.
        * Releasing A lets it commit (201). A retry of B with the same key then
          replays (201, Idempotent-Replayed: true) and the handler counter is
          still 1 (handler ran once).
        Each thread closes its database connection at the end.
        """
        import apps.core.test_urls as test_urls

        test_urls._lock_started.clear()
        test_urls._lock_release.clear()
        test_urls._lock_handler_calls = 0

        results = []
        errors = []

        def holder_thread():
            """Thread A: starts first, runs handler, waits to be released."""
            try:
                connection.close_if_unusable_or_obsolete()
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
                response = client.post(
                    "/api/v1/test-lock-timeout/",
                    {"test": "data"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=self.key,
                )
                results.append(("holder", response.status_code, dict(response.headers)))
            except Exception as e:  # noqa: BLE001
                errors.append(("holder", e))
            finally:
                connection.close()

        def waiter_thread():
            """Thread B: starts after A signals started, must block + time out."""
            try:
                # Wait until the holder has entered the handler (advisory lock held)
                test_urls._lock_started.wait(timeout=10)
                connection.close_if_unusable_or_obsolete()
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
                response = client.post(
                    "/api/v1/test-lock-timeout/",
                    {"test": "data"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=self.key,
                )
                results.append(
                    ("waiter", response.status_code, response.json(), dict(response.headers))
                )
            except Exception as e:  # noqa: BLE001
                errors.append(("waiter", e))
            finally:
                connection.close()

        t1 = Thread(target=holder_thread)
        t2 = Thread(target=waiter_thread)
        t1.start()
        t2.start()

        # Waiter must time out on the advisory lock while the holder still holds it.
        t2.join(timeout=15)

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 1)  # only the waiter has finished so far

        waiter_result = results[0]
        self.assertEqual(waiter_result[0], "waiter")
        self.assertEqual(waiter_result[1], status.HTTP_409_CONFLICT)
        self.assertEqual(waiter_result[2]["code"], "IDEMPOTENCY_IN_PROGRESS")
        self.assertEqual(waiter_result[3].get("Retry-After"), "2")
        # Handler must not have run for the waiter
        self.assertEqual(test_urls._lock_handler_calls, 1)  # holder only

        # Release the holder: it commits (201) and the advisory lock is released.
        test_urls._lock_release.set()
        t1.join(timeout=15)

        self.assertEqual(len(results), 2)  # holder now finished too
        holder_result = next(r for r in results if r[0] == "holder")
        self.assertEqual(holder_result[1], status.HTTP_201_CREATED)
        self.assertEqual(holder_result[2].get("Idempotent-Replayed"), None)

        # Handler ran exactly once (holder), no duplicate record
        self.assertEqual(test_urls._lock_handler_calls, 1)
        self.assertEqual(
            IdempotencyRecord.objects.filter(user_id=self.user.id, key=self.key).count(), 1
        )
        from apps.core.models import AuditLog

        self.assertEqual(AuditLog.objects.filter(action="test.idempotency_lock_timeout").count(), 1)

        # Retry B with the same key: must replay the stored response
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
        retry_response = client.post(
            "/api/v1/test-lock-timeout/",
            {"test": "data"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=self.key,
        )
        self.assertEqual(retry_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(retry_response.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(retry_response.json()["result"], "success")
        # Handler counter still 1: the retry did not re-run the handler
        self.assertEqual(test_urls._lock_handler_calls, 1)
        self.assertEqual(
            IdempotencyRecord.objects.filter(user_id=self.user.id, key=self.key).count(), 1
        )

    @override_settings(ROOT_URLCONF="apps.core.test_urls")
    def test_lock_timeout_not_triggered_for_handler_wait(self):
        """Lock timeout applies only to insert, not to handler execution.

        A handler that holds a long lock wait should NOT be reported as
        IDEMPOTENCY_IN_PROGRESS - the lock_timeout is only for the insert.
        """
        key = "550e8400-e29b-41d4-a716-446655440031"
        results = []
        errors = []

        def holder_thread():
            """Thread that starts first and uses test-idempotency with wait."""
            try:
                connection.close_if_unusable_or_obsolete()
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
                # Enable wait before write for this request
                import apps.core.test_urls as test_urls

                test_urls._wait_before_write = 2
                try:
                    response = client.post(
                        "/api/v1/test-idempotency/",
                        {"test": "data"},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY=key,
                    )
                    results.append(("holder", response.status_code, response.json()))
                finally:
                    test_urls._wait_before_write = 0
            except Exception as e:
                errors.append(("holder", e))
            finally:
                connection.close()

        def waiter_thread():
            """Thread that uses same key but different path (should be 409 REUSED)."""
            try:
                time.sleep(0.1)
                connection.close_if_unusable_or_obsolete()
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
                response = client.post(
                    "/api/v1/test-idempotency-other/",
                    {"test": "data"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=key,
                )
                results.append(("waiter", response.status_code, response.json()))
            except Exception as e:
                errors.append(("waiter", e))
            finally:
                connection.close()

        t1 = Thread(target=holder_thread)
        t2 = Thread(target=waiter_thread)
        t1.start()
        time.sleep(0.05)
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 2)

        # Holder should succeed
        holder_result = next(r for r in results if r[0] == "holder")
        self.assertEqual(holder_result[1], status.HTTP_201_CREATED)

        # Waiter on different path should get 409 REUSED (not IN_PROGRESS)
        waiter_result = next(r for r in results if r[0] == "waiter")
        self.assertEqual(waiter_result[1], status.HTTP_409_CONFLICT)
        self.assertEqual(waiter_result[2]["code"], "IDEMPOTENCY_KEY_REUSED")

    @override_settings(ROOT_URLCONF="apps.core.test_urls", IDEMPOTENCY_LOCK_TIMEOUT_MS=300)
    def test_handler_waits_on_different_lock_succeeds(self):
        """Handler waiting on a *different* lock succeeds (lock_timeout restored).

        With IDEMPOTENCY_LOCK_TIMEOUT_MS set small (300ms), the advisory-lock
        acquisition for the idempotency key must fail fast, but once the insert
        succeeds, lock_timeout is restored before the handler runs. The handler
        then waits on a different advisory lock held by another thread and
        completes normally instead of failing with IDEMPOTENCY_IN_PROGRESS.
        """
        from django.db import connection, transaction

        import apps.core.test_urls as test_urls

        test_urls._wait_on_different_lock = True
        results = []
        errors = []
        key = "550e8400-e29b-41d4-a716-446655440050"

        def holder_thread():
            """Holds a different advisory lock for ~2 seconds."""
            try:
                connection.close_if_unusable_or_obsolete()
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT pg_advisory_xact_lock(%s)",
                            [test_urls._different_lock_key],
                        )
                    time.sleep(2)
            except Exception as e:  # noqa: BLE001
                errors.append(("holder", e))
            finally:
                connection.close()

        def request_thread():
            """Runs the idempotent handler; it waits on the same different lock."""
            try:
                connection.close_if_unusable_or_obsolete()
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")
                response = client.post(
                    "/api/v1/test-different-lock/",
                    {"test": "data"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=key,
                )
                results.append(response.status_code)
            except Exception as e:  # noqa: BLE001
                errors.append(("requester", e))
            finally:
                connection.close()

        t1 = Thread(target=holder_thread)
        t2 = Thread(target=request_thread)
        t1.start()
        time.sleep(0.3)  # Ensure holder acquires the different lock first
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 1)
        # Must be 201, NOT 409 IDEMPOTENCY_IN_PROGRESS (proves lock_timeout restored)
        self.assertEqual(results[0], status.HTTP_201_CREATED)

        test_urls._wait_on_different_lock = False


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
