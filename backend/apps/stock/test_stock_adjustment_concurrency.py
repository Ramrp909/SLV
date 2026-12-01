"""Concurrency tests for POST /api/v1/stock/adjustments/ - idempotency + row lock under threads."""

import threading
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory, force_authenticate
from testsupport.factories import ensure_seed_data, give_opening_stock, make_owner, make_product

from apps.core.models import AuditLog
from apps.stock.models import StockMovement
from apps.stock.selectors import verify_product_ledger
from apps.stock.views import AdjustmentView

pytestmark = pytest.mark.concurrency

KEY_UUID = "00000000-0000-0000-0000-000000000001"
KEY_A = "00000000-0000-0000-0000-000000000002"
KEY_B = "00000000-0000-0000-0000-000000000003"
BASE_BODY = {"direction": "OUT", "quantity": "1", "reason_code": "DAMAGE"}


class TestAdjustmentConcurrency(TransactionTestCase):
    """Real threads against the adjustment view; each thread closes its connection."""

    def setUp(self):
        ensure_seed_data()
        self.user = make_owner()
        self.product = make_product(product_code="CONC-2")
        give_opening_stock(self.product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
        self.factory = APIRequestFactory()

    def _post(self, key, body):
        request = self.factory.post("/api/v1/stock/adjustments/", body, format="json")
        force_authenticate(request, self.user)
        request.META["HTTP_IDEMPOTENCY-KEY"] = key
        try:
            return AdjustmentView.as_view()(request)
        finally:
            connection.close()

    def test_same_idempotency_key_exactly_one_movement(self):
        results = []
        errors = []

        def worker():
            try:
                results.append(self._post(KEY_UUID, dict(BASE_BODY, product=self.product.id)))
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
        self.assertEqual(
            StockMovement.objects.filter(product=self.product, movement_type="ADJ_OUT").count(), 1
        )
        self.assertEqual(AuditLog.objects.filter(action="stock.adjustment_recorded").count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("9.000"))

    def test_two_keys_out_of_six_from_stock_ten(self):
        results = []

        def worker(key):
            results.append(self._post(key, dict(BASE_BODY, product=self.product.id, quantity="6")))

        t1 = threading.Thread(target=worker, args=(KEY_A,))
        t2 = threading.Thread(target=worker, args=(KEY_B,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(results), 2)
        statuses = sorted(response.status_code for response in results)
        self.assertEqual(statuses, [201, 409])
        self.assertEqual(
            StockMovement.objects.filter(product=self.product, movement_type="ADJ_OUT").count(), 1
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("4.000"))
        self.assertTrue(verify_product_ledger(self.product.id).ok)
        last = StockMovement.objects.filter(product=self.product).latest("id")
        self.assertEqual(self.product.qty_on_hand, last.qty_after)

    def test_ten_threads_out_of_one_from_stock_five(self):
        product = make_product(product_code="CONC-3")
        give_opening_stock(product, Decimal("5"), Decimal("100"), date(2026, 1, 1))
        results = []
        errors = []

        def worker(key):
            try:
                results.append(self._post(key, dict(BASE_BODY, product=product.id)))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        keys = [f"00000000-0000-0000-0000-0000000000{i:02d}" for i in range(10, 20)]
        threads = [threading.Thread(target=worker, args=(k,)) for k in keys]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results), 10)
        statuses = sorted(response.status_code for response in results)
        self.assertEqual(statuses, [201, 201, 201, 201, 201, 409, 409, 409, 409, 409])
        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("0.000"))
        self.assertTrue(verify_product_ledger(product.id).ok)
        movements = StockMovement.objects.filter(product=product).order_by("id")
        self.assertTrue(all(movement.qty_after >= 0 for movement in movements))
        self.assertEqual(product.qty_on_hand, movements.last().qty_after)
