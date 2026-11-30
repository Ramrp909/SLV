from datetime import datetime
from decimal import Decimal

import pytest
from common.errors import (
    INSUFFICIENT_STOCK,
    STOCK_NOT_TRACKED,
    VALIDATION_ERROR,
)
from django.db import transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIRequestFactory
from testsupport.legacy_stock import (
    ADJ_OUT,
    OPENING,
    SALE,
    TODAY,
    User,
    _movement,
    _product,
    _settings,
)

from apps.catalog.models import Product
from apps.catalog.serializers import ProductSerializer
from apps.catalog.services import ProductService
from apps.core.models import AuditLog
from apps.stock.exceptions import StockError
from apps.stock.models import StockMovement
from apps.stock.services import StockService

pytestmark = pytest.mark.db


class TestStockServiceValidation(TestCase):
    """Request validation."""

    def setUp(self):
        _settings(allow_negative_stock=False)
        self.product = _product(product_code="VAL-1")

    def test_quantity_must_be_decimal(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100")
                        ),
                        _movement(
                            self.product.id, OPENING, 5, TODAY, unit_cost=Decimal("100")
                        ),  # int, not Decimal
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_quantity_must_be_greater_than_zero(self):
        for bad in (Decimal("0"), Decimal("-1")):
            with self.subTest(quantity=bad):
                with self.assertRaises(StockError) as cm:
                    with transaction.atomic():
                        StockService.apply_movements(
                            [
                                _movement(
                                    self.product.id, OPENING, bad, TODAY, unit_cost=Decimal("100")
                                )
                            ]
                        )
                self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_quantity_must_have_at_most_three_decimals(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id,
                            OPENING,
                            Decimal("5.0001"),
                            TODAY,
                            unit_cost=Decimal("100"),
                        ),
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_quantity_three_decimals_accepted(self):
        with transaction.atomic():
            StockService.apply_movements(
                [
                    _movement(
                        self.product.id, OPENING, Decimal("5.000"), TODAY, unit_cost=Decimal("100")
                    )
                ]
            )
        movement = StockMovement.objects.get()
        self.assertEqual(movement.quantity, Decimal("5.000"))

    def test_movement_date_must_be_a_date_not_datetime(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id,
                            OPENING,
                            Decimal("5"),
                            datetime(2026, 11, 5, 10, 0),
                            unit_cost=Decimal("100"),
                        ),
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)

    def test_unknown_product_refused(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [_movement(999999, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_untracked_product_refused(self):
        product = _product(product_code="VAL-2", track_stock=False)
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [_movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))]
                )
        self.assertEqual(cm.exception.code, STOCK_NOT_TRACKED)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_inactive_product_allowed(self):
        product = _product(product_code="VAL-3", is_active=False)
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
        self.assertEqual(movement.qty_after, Decimal("5"))
        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("5"))
        self.assertFalse(product.is_active)

    def test_fractional_quantity_refused_when_not_allowed(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id,
                            OPENING,
                            Decimal("5.5"),
                            TODAY,
                            unit_cost=Decimal("100"),
                        )
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_fractional_quantity_accepted_when_allowed(self):
        product = _product(product_code="VAL-4", allow_fractional_qty=True)
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(product.id, OPENING, Decimal("5.500"), TODAY, unit_cost=Decimal("100"))
            )
        self.assertEqual(movement.qty_after, Decimal("5.500"))

    def test_opening_requires_unit_cost(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [_movement(self.product.id, OPENING, Decimal("5"), TODAY)]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)

    def test_opening_unit_cost_must_be_non_negative(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("-1")
                        )
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)

    def test_opening_refused_when_product_already_has_stock(self):
        # simulates stock history; the stock engine writes this field in production
        Product.objects.filter(pk=self.product.pk).update(qty_on_hand=Decimal("3"))
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100")
                        )
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_opening_refused_when_product_already_has_movements(self):
        with transaction.atomic():
            StockService.apply_movements(
                [_movement(self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))]
            )
        # second opening on the same product
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100")
                        )
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_unit_cost_rejected_on_outflow(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100")
                        ),
                        _movement(
                            self.product.id, SALE, Decimal("3"), TODAY, unit_cost=Decimal("50")
                        ),
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_adj_out_requires_reason(self):
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(
                            self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100")
                        ),
                        _movement(self.product.id, ADJ_OUT, Decimal("3"), TODAY, reason=""),
                    ]
                )
        self.assertEqual(cm.exception.code, VALIDATION_ERROR)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_adj_out_with_reason_ok(self):
        with transaction.atomic():
            StockService.apply_movements(
                [
                    _movement(
                        self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100")
                    ),
                    _movement(self.product.id, ADJ_OUT, Decimal("3"), TODAY, reason="damage"),
                ]
            )
        self.assertEqual(StockMovement.objects.count(), 2)


class TestStockServiceOpensAndSales(TestCase):
    """OPENING and SALE behaviour."""

    def setUp(self):
        _settings(allow_negative_stock=False)
        self.product = _product(product_code="OS-1")

    def test_opening_sets_quantity_and_average(self):
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(
                    self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("350.1234")
                )
            )
        self.assertEqual(movement.quantity, Decimal("10.000"))
        self.assertEqual(movement.unit_cost, Decimal("350.1234"))
        self.assertEqual(movement.qty_after, Decimal("10.000"))
        self.assertEqual(movement.avg_cost_after, Decimal("350.1234"))
        self.assertEqual(movement.avg_before, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("10.000"))
        self.assertEqual(self.product.avg_buying_price, Decimal("350.1234"))
        self.assertIsNone(self.product.last_buying_price)

    def test_opening_unit_cost_quantised_to_4_dp(self):
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(
                    self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100.00005")
                )
            )
        self.assertEqual(movement.unit_cost, Decimal("100.0001"))

    def test_sale_reduces_quantity_and_stores_cost_snapshot(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(
                    self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("350.0000")
                )
            )
            movement = StockService.apply_movement(
                _movement(self.product.id, SALE, Decimal("4"), TODAY)
            )
        self.assertEqual(movement.quantity, Decimal("-4.000"))
        self.assertEqual(movement.unit_cost, Decimal("350.0000"))  # cost snapshot = average before
        self.assertEqual(movement.avg_cost_after, Decimal("350.0000"))
        self.assertEqual(movement.avg_before, Decimal("350.0000"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("6.000"))
        self.assertEqual(self.product.avg_buying_price, Decimal("350.0000"))

    def test_sale_when_never_costed_keeps_nulls(self):
        _settings(allow_negative_stock=True)
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(self.product.id, SALE, Decimal("1"), TODAY)
            )
        self.assertIsNone(movement.unit_cost)
        self.assertIsNone(movement.avg_cost_after)
        self.assertIsNone(movement.avg_before)
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("-1.000"))

    def test_sell_exactly_remaining_quantity_succeeds(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
            movement = StockService.apply_movement(
                _movement(self.product.id, SALE, Decimal("5"), TODAY)
            )
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("0"))
        self.assertEqual(movement.qty_after, Decimal("0"))

    def test_negative_stock_blocked_with_insufficient_stock(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("3"), TODAY, unit_cost=Decimal("100"))
            )
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movement(_movement(self.product.id, SALE, Decimal("5"), TODAY))
        self.assertEqual(cm.exception.code, INSUFFICIENT_STOCK)
        message = cm.exception.message
        self.assertIn(self.product.product_code, message)
        self.assertIn("3", message)  # available
        self.assertIn("5", message)  # requested
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("3"))
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_negative_stock_allowed_when_setting_on(self):
        _settings(allow_negative_stock=True)
        with transaction.atomic():
            movement = StockService.apply_movement(
                _movement(self.product.id, SALE, Decimal("5"), TODAY)
            )
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("-5.000"))
        self.assertEqual(movement.qty_after, Decimal("-5.000"))
        self.assertIsNone(movement.avg_cost_after)

    def test_avg_never_changes_on_outflow(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(
                    self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100.5555")
                )
            )
            StockService.apply_movement(_movement(self.product.id, SALE, Decimal("3"), TODAY))
            StockService.apply_movement(
                _movement(self.product.id, ADJ_OUT, Decimal("2"), TODAY, reason="loss")
            )
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("5.000"))
        self.assertEqual(self.product.avg_buying_price, Decimal("100.5555"))
        last = StockMovement.objects.last()
        self.assertEqual(last.avg_cost_after, Decimal("100.5555"))


class TestStockServiceBatch(TestCase):
    """Batch behaviour: atomicity, ordering, locking visibility."""

    def setUp(self):
        _settings(allow_negative_stock=False)
        self.product = _product(product_code="BT-1")

    def test_requests_for_same_product_see_each_other(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100"))
            )
        with self.assertRaises(StockError) as cm:
            with transaction.atomic():
                StockService.apply_movements(
                    [
                        _movement(self.product.id, SALE, Decimal("6"), TODAY),
                        _movement(
                            self.product.id, SALE, Decimal("5"), TODAY
                        ),  # only 4 left after the first
                    ]
                )
        self.assertEqual(cm.exception.code, INSUFFICIENT_STOCK)
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("10"))  # whole batch rolled back
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_batch_all_or_nothing_when_later_request_fails(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100"))
            )
        try:
            with transaction.atomic():  # outer transaction keeps being used
                StockService.apply_movements(
                    [
                        _movement(self.product.id, SALE, Decimal("2"), TODAY),
                        _movement(self.product.id, SALE, Decimal("9"), TODAY),  # fails
                    ]
                )
        except StockError:
            pass
        # outer transaction still usable
        with transaction.atomic():
            StockService.apply_movement(_movement(self.product.id, SALE, Decimal("1"), TODAY))
        self.product.refresh_from_db()
        self.assertEqual(
            self.product.qty_on_hand, Decimal("9")
        )  # 10 - 1, nothing from failed batch
        self.assertEqual(StockMovement.objects.count(), 2)

    def test_movements_returned_in_request_order(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100"))
            )
            movements = StockService.apply_movements(
                [
                    _movement(self.product.id, SALE, Decimal("2"), TODAY),
                    _movement(self.product.id, ADJ_OUT, Decimal("1"), TODAY, reason="r"),
                ]
            )
        self.assertEqual(len(movements), 2)
        self.assertEqual(movements[0].quantity, Decimal("-2.000"))
        self.assertEqual(movements[1].quantity, Decimal("-1.000"))
        self.assertEqual(movements[0].avg_before, Decimal("100.0000"))
        self.assertEqual(movements[1].avg_before, Decimal("100.0000"))

    def test_product_row_matches_last_movement(self):
        with transaction.atomic():
            StockService.apply_movement(
                _movement(
                    self.product.id, OPENING, Decimal("10"), TODAY, unit_cost=Decimal("100.5555")
                )
            )
            m1 = StockService.apply_movement(_movement(self.product.id, SALE, Decimal("3"), TODAY))
        product = Product.objects.get(pk=self.product.id)
        self.assertEqual(product.qty_on_hand, m1.qty_after)
        self.assertEqual(product.avg_buying_price, m1.avg_cost_after)

    def test_updated_at_changes_and_other_columns_untouched(self):
        self.product.selling_price = Decimal("450")
        self.product.save()
        before = Product.objects.get(pk=self.product.id).updated_at
        with transaction.atomic():
            StockService.apply_movement(
                _movement(self.product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
        product = Product.objects.get(pk=self.product.id)
        self.assertNotEqual(product.updated_at, before)
        self.assertEqual(product.selling_price, Decimal("450"))
        self.assertEqual(product.last_buying_price, None)


class TestLostUpdateProtection(TestCase):
    """A stale Product copy must not overwrite stock fields written by StockService."""

    def setUp(self):
        _settings()
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        self.factory = APIRequestFactory()

    def _request(self):
        request = self.factory.post("/api/v1/products/x/")
        request.user = self.user
        request.META = {"REMOTE_ADDR": "127.0.0.1"}
        return request

    def test_service_update_with_explicit_update_fields_keeps_stock_quantity(self):
        product = _product(product_code="LU-1")
        with transaction.atomic():
            StockService.apply_movement(
                _movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("5"))

        # Stale in-memory copy carries an outdated qty_on_hand; only the name
        # is updated through the service, so the quantity must survive.
        stale = Product.objects.get(pk=product.id)
        stale.qty_on_hand = Decimal("0")
        serializer = ProductSerializer(
            instance=stale, data={"product_code": "LU-1-RENAMED"}, partial=True
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        ProductService.update_product_with_audit(stale, serializer, self._request())

        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("5"))  # unchanged by the name update
        self.assertEqual(product.product_code, "LU-1-RENAMED")
        self.assertEqual(product.avg_buying_price, Decimal("100.0000"))


class TestNoAuditEntriesByStockService(TestCase):
    """StockService writes no audit entries per movement."""

    def test_no_audit_entry_per_movement(self):
        before = AuditLog.objects.count()
        product = _product(product_code="NA-1")
        with transaction.atomic():
            StockService.apply_movement(
                _movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
            StockService.apply_movement(_movement(product.id, SALE, Decimal("2"), TODAY))
        self.assertEqual(AuditLog.objects.count(), before)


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
