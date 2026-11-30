from datetime import date
from threading import Thread

import pytest
from django.db import (
    connection,
    transaction,
)
from django.test import TransactionTestCase

from apps.core.idempotency import (
    _postgres_sqlstate,
)
from apps.core.models import AppSettings, NumberSeries
from apps.core.services import next_number

pytestmark = pytest.mark.concurrency


class TestNextNumberConcurrency(TransactionTestCase):
    """Concurrency tests for next_number."""

    def setUp(self):
        NumberSeries.objects.all().delete()
        settings = AppSettings.get_settings()
        settings.invoice_prefix = "INV"
        settings.series_start_number = 1
        settings.financial_year_start_month = 4
        settings.save()

    def test_concurrency_20_threads_unique_contiguous(self):
        """Test 20 threads produce 20 unique, contiguous serials."""
        results = []
        errors = []

        def worker():
            try:
                # Each thread needs its own database connection
                connection.close_if_unusable_or_obsolete()
                with transaction.atomic():
                    result = next_number("INV", date(2026, 11, 5))
                    results.append(result)
            except Exception as e:
                errors.append(e)
            finally:
                # Ensure connection is closed after each thread
                connection.close()

        threads = [Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results), 20)

        # Extract serial numbers and verify they are contiguous
        serials = sorted([int(r.split("/")[-1]) for r in results])
        self.assertEqual(serials, list(range(1, 21)))

        # Verify format is correct for all results
        for r in results:
            self.assertTrue(r.startswith("INV/261105/"))


class TestNextNumberConcurrencyNewFY(TransactionTestCase):
    """Concurrency test for creating a new financial year row."""

    def setUp(self):
        NumberSeries.objects.all().delete()
        settings = AppSettings.get_settings()
        settings.invoice_prefix = "INV"
        settings.series_start_number = 1
        settings.financial_year_start_month = 4
        settings.save()

    def test_concurrency_20_threads_new_fy_creation(self):
        """Test 20 threads creating a new FY row produce 20 unique, contiguous serials."""
        results = []
        errors = []

        def worker():
            try:
                # Each thread needs its own database connection
                connection.close_if_unusable_or_obsolete()
                with transaction.atomic():
                    # Use a date in a FY that doesn't exist yet (2028-01-01 = FY 28-29)
                    result = next_number("INV", date(2028, 1, 1))
                    results.append(result)
            except Exception as e:
                errors.append(e)
            finally:
                connection.close()

        threads = [Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results), 20)

        # Extract serial numbers and verify they are contiguous
        serials = sorted([int(r.split("/")[-1]) for r in results])
        self.assertEqual(serials, list(range(1, 21)))

        # Verify format is correct for all results
        for r in results:
            self.assertTrue(r.startswith("INV/280101/"))


class TestRealLockNotAvailable(TransactionTestCase):
    """Test that the real psycopg.errors.LockNotAvailable is detected against the DB."""

    def test_real_lock_not_available_detected(self):
        """A real lock-not-available from psycopg 3 yields SQLSTATE 55P03."""
        import time
        from threading import Thread

        import psycopg
        from django.conf import settings

        results = []
        lock_key = 987654325

        db_params = {
            "host": settings.DATABASES["default"]["HOST"],
            "port": settings.DATABASES["default"]["PORT"],
            "dbname": settings.DATABASES["default"]["NAME"],
            "user": settings.DATABASES["default"]["USER"],
            "password": settings.DATABASES["default"]["PASSWORD"],
        }

        def holder():
            """Acquire and hold an advisory lock for ~2 seconds."""
            try:
                conn = psycopg.connect(**db_params)
                conn.autocommit = False
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(%s)", [lock_key])
                time.sleep(2)
                conn.commit()
            except Exception as e:  # noqa: BLE001
                results.append(("holder", e))
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

        def waiter():
            """Try to acquire the same lock with a 100ms timeout."""
            try:
                time.sleep(0.2)
                conn = psycopg.connect(**db_params)
                conn.autocommit = False
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '100ms'")
                    try:
                        cur.execute("SELECT pg_advisory_xact_lock(%s)", [lock_key])
                        results.append(("waiter", "ACQUIRED"))
                    except Exception as exc:  # noqa: BLE001
                        results.append(("waiter", exc))
                conn.rollback()
            except Exception as e:  # noqa: BLE001
                results.append(("waiter-outer", e))
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

        t1 = Thread(target=holder)
        t2 = Thread(target=waiter)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        waiter_exc = next((r[1] for r in results if r[0] == "waiter"), None)
        self.assertIsNotNone(waiter_exc, "waiter should have received a lock error")

        # The real driver exception (psycopg.errors.LockNotAvailable) exposes SQLSTATE 55P03
        self.assertEqual(_postgres_sqlstate(waiter_exc), "55P03")
