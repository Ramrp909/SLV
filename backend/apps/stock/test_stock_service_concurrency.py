from decimal import Decimal
from threading import Thread

import pytest
from django.db import connection, transaction
from django.test import TransactionTestCase
from testsupport.legacy_stock import OPENING, SALE, TODAY, _movement, _product, _settings

from apps.stock.models import StockMovement
from apps.stock.services import StockService

pytestmark = pytest.mark.concurrency


class TestStockServiceDeadlockSafe(TransactionTestCase):
    """Fixed lock order must not deadlock, even with reversed request order."""

    def setUp(self):
        _settings(allow_negative_stock=False)
        self.product_a = _product(product_code="DL-A")
        self.product_b = _product(product_code="DL-B")
        with transaction.atomic():
            StockService.apply_movement(
                _movement(
                    self.product_a.id, OPENING, Decimal("100000"), TODAY, unit_cost=Decimal("100")
                )
            )
            StockService.apply_movement(
                _movement(
                    self.product_b.id, OPENING, Decimal("100000"), TODAY, unit_cost=Decimal("100")
                )
            )

    def _worker(self, first_id, second_id, errors, results):
        try:
            connection.close_if_unusable_or_obsolete()
            for _ in range(20):
                with transaction.atomic():
                    movements = StockService.apply_movements(
                        [
                            _movement(first_id, SALE, Decimal("1"), TODAY),
                            _movement(second_id, SALE, Decimal("1"), TODAY),
                        ]
                    )
                    results.append(len(movements))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    def test_reverse_lock_order_does_not_deadlock(self):
        errors = []
        results_a = []
        results_b = []
        t1 = Thread(
            target=self._worker, args=(self.product_a.id, self.product_b.id, errors, results_a)
        )
        t2 = Thread(
            target=self._worker, args=(self.product_b.id, self.product_a.id, errors, results_b)
        )
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results_a), 20)
        self.assertEqual(len(results_b), 20)
        self.product_a.refresh_from_db()
        self.product_b.refresh_from_db()
        self.assertEqual(self.product_a.qty_on_hand, Decimal("99960"))
        self.assertEqual(self.product_b.qty_on_hand, Decimal("99960"))
        self.assertEqual(StockMovement.objects.count(), 82)
