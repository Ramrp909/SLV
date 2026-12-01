"""Concurrency tests for POST /api/v1/stock/opening/ - idempotency + row lock under threads."""

import threading
from decimal import Decimal

import pytest
from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory, force_authenticate
from testsupport.factories import ensure_seed_data, make_owner, make_product

from apps.stock.models import StockMovement
from apps.stock.views import OpeningView

pytestmark = pytest.mark.concurrency

KEY_UUID = "00000000-0000-0000-0000-000000000001"
KEY_A = "00000000-0000-0000-0000-000000000002"
KEY_B = "00000000-0000-0000-0000-000000000003"
BODY = {"quantity": "10", "unit_cost": "100"}


class TestOpeningConcurrency(TransactionTestCase):
    """Real threads against the opening view; each thread closes its connection."""

    def setUp(self):
        ensure_seed_data()
        self.user = make_owner()
        self.product = make_product(product_code="CONC-1")
        self.factory = APIRequestFactory()

    def _post(self, key, body):
        request = self.factory.post("/api/v1/stock/opening/", body, format="json")
        force_authenticate(request, self.user)
        request.META["HTTP_IDEMPOTENCY-KEY"] = key
        try:
            return OpeningView.as_view()(request)
        finally:
            connection.close()

    def test_same_idempotency_key_exactly_one_movement(self):
        results = []
        errors = []

        def worker():
            try:
                results.append(self._post(KEY_UUID, dict(BODY, product=self.product.id)))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results), 8)
        self.assertTrue(all(response.status_code == 201 for response in results))
        bodies = [response.data for response in results]
        self.assertTrue(all(body == bodies[0] for body in bodies))
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(
            StockMovement.objects.filter(product=self.product).first().quantity, Decimal("10")
        )

    def test_different_keys_on_one_product_one_201_one_409(self):
        results = []

        def worker(key):
            results.append(self._post(key, dict(BODY, product=self.product.id)))

        t1 = threading.Thread(target=worker, args=(KEY_A,))
        t2 = threading.Thread(target=worker, args=(KEY_B,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(results), 2)
        statuses = sorted(response.status_code for response in results)
        self.assertEqual(statuses, [201, 409])
        # Only one opening was actually applied.
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("10"))
