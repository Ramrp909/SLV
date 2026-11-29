from decimal import Decimal
from threading import Thread

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TransactionTestCase
from testsupport.legacy_stock import OPENING, SALE, TODAY, _movement, _product, _settings

from apps.catalog.models import Product
from apps.stock.models import StockMovement
from apps.stock.services import StockService

pytestmark = pytest.mark.concurrency


class TestStockMovementAppendOnly(TransactionTestCase):
    """Append-only enforcement in three layers."""

    def setUp(self):
        self.product = _product()
        self.movement = StockMovement.objects.create(
            product=self.product,
            movement_type=OPENING,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            qty_after=Decimal("5"),
            avg_cost_after=Decimal("100"),
            movement_date=TODAY,
        )

    def test_save_existing_row_raises(self):
        self.movement.quantity = Decimal("999")
        with self.assertRaises(ValidationError):
            self.movement.save()

    def test_delete_raises(self):
        with self.assertRaises(ValidationError):
            self.movement.delete()

    def test_queryset_update_blocked(self):
        with self.assertRaises(ValidationError):
            StockMovement.objects.filter(pk=self.movement.pk).update(quantity=Decimal("999"))

    def test_queryset_delete_blocked(self):
        with self.assertRaises(ValidationError):
            StockMovement.objects.filter(pk=self.movement.pk).delete()

    def test_queryset_bulk_update_blocked(self):
        entries = list(StockMovement.objects.all())
        entries[0].quantity = Decimal("999")
        with self.assertRaises(ValidationError):
            StockMovement.objects.bulk_update(entries, ["quantity"])

    def test_raw_sql_update_blocked_by_trigger(self):
        with self.assertRaises(Exception) as cm:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE stock_stockmovement SET quantity = 999 WHERE id = %s",
                        [self.movement.pk],
                    )
        self.assertIn("append-only", str(cm.exception).lower())

    def test_raw_sql_delete_blocked_by_trigger(self):
        with self.assertRaises(Exception) as cm:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM stock_stockmovement WHERE id = %s",
                        [self.movement.pk],
                    )
        self.assertIn("append-only", str(cm.exception).lower())

    def test_truncate_allowed_for_test_cleanup(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("TRUNCATE TABLE stock_stockmovement RESTART IDENTITY CASCADE")
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_bulk_create_works(self):
        StockMovement.objects.bulk_create(
            [
                StockMovement(
                    product=self.product,
                    movement_type=OPENING,
                    quantity=Decimal("1"),
                    unit_cost=Decimal("10"),
                    qty_after=Decimal("1"),
                    avg_cost_after=Decimal("10"),
                    movement_date=TODAY,
                ),
                StockMovement(
                    product=self.product,
                    movement_type=OPENING,
                    quantity=Decimal("2"),
                    unit_cost=Decimal("20"),
                    qty_after=Decimal("2"),
                    avg_cost_after=Decimal("20"),
                    movement_date=TODAY,
                ),
            ]
        )
        self.assertEqual(StockMovement.objects.count(), 3)


class TestStockServiceEntryRequirement(TransactionTestCase):
    """apply_movements must be called inside transaction.atomic()."""

    def test_called_outside_transaction_raises_runtime_error_and_writes_nothing(self):
        from django.db import transaction as tx

        conn = tx.get_connection()
        self.assertFalse(conn.in_atomic_block)
        product = _product(product_code="RE-1")
        with self.assertRaises(RuntimeError) as cm:
            StockService.apply_movements(
                [_movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))]
            )
        self.assertIn("transaction.atomic", str(cm.exception))
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(Product.objects.get(pk=product.id).qty_on_hand, Decimal("0"))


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
