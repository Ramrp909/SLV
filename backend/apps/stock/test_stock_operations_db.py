"""DB tests for apps/stock/operations.py - record_opening_stock business rules."""

from datetime import date
from decimal import Decimal

import pytest
from common.errors import OPENING_NOT_ALLOWED, STOCK_NOT_TRACKED
from django.test import TestCase
from testsupport.factories import ensure_seed_data, make_product

from apps.core.models import AuditLog
from apps.stock.exceptions import StockError
from apps.stock.models import MovementType, StockMovement
from apps.stock.operations import record_opening_stock

pytestmark = pytest.mark.db


class TestRecordOpeningStock(TestCase):
    """record_opening_stock writes one OPENING movement + one audit entry atomically."""

    def setUp(self):
        ensure_seed_data()
        self.product = make_product(product_code="OPEN-1")

    def _call(
        self, quantity=Decimal("10"), unit_cost=Decimal("100"), movement_date=date(2026, 1, 1)
    ):
        return record_opening_stock(
            product_id=self.product.id,
            quantity=quantity,
            unit_cost=unit_cost,
            movement_date=movement_date,
            request=None,
        )

    def test_opening_writes_movement_and_audit_with_before_after(self):
        movement, snapshot = self._call()
        self.assertEqual(movement.movement_type, MovementType.OPENING)
        self.assertEqual(movement.quantity, Decimal("10"))
        self.assertEqual(movement.qty_after, Decimal("10"))
        self.assertEqual(movement.avg_cost_after, Decimal("100.0000"))
        self.assertEqual(movement.reference_type, "opening")
        self.assertEqual(movement.reference_id, str(self.product.id))

        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("10"))
        self.assertEqual(self.product.avg_buying_price, Decimal("100.0000"))

        audits = AuditLog.objects.filter(action="stock.opening_recorded")
        self.assertEqual(audits.count(), 1)
        entry = audits.first()
        self.assertEqual(entry.entity_type, "product")
        self.assertEqual(entry.entity_id, str(self.product.id))
        self.assertEqual(entry.before_json, {"qty_on_hand": "0.000", "avg_buying_price": None})
        self.assertEqual(entry.after_json["qty_on_hand"], "10.000")
        self.assertEqual(entry.after_json["avg_buying_price"], "100.0000")
        self.assertEqual(entry.after_json["movement_id"], str(movement.id))

        self.assertEqual(snapshot["id"], self.product.id)
        self.assertEqual(snapshot["product_code"], "OPEN-1")
        self.assertEqual(snapshot["qty_on_hand"], Decimal("10.000"))
        self.assertEqual(snapshot["avg_buying_price"], Decimal("100.0000"))

    def test_second_opening_rejected_without_extra_movement_or_audit(self):
        self._call()
        movements_before = StockMovement.objects.count()
        audits_before = AuditLog.objects.filter(action="stock.opening_recorded").count()
        with self.assertRaises(StockError) as cm:
            self._call(
                quantity=Decimal("5"), unit_cost=Decimal("100"), movement_date=date(2026, 1, 2)
            )
        self.assertEqual(cm.exception.code, OPENING_NOT_ALLOWED)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertEqual(
            AuditLog.objects.filter(action="stock.opening_recorded").count(), audits_before
        )

    def test_opening_after_stock_from_another_movement_rejected(self):
        from testsupport.factories import give_opening_stock

        give_opening_stock(self.product, Decimal("5"), Decimal("50"), date(2026, 1, 1))
        with self.assertRaises(StockError) as cm:
            self._call()
        self.assertEqual(cm.exception.code, OPENING_NOT_ALLOWED)

    def test_inactive_product_allowed(self):
        self.product.is_active = False
        self.product.save(update_fields=["is_active", "updated_at"])
        movement, _ = self._call()
        self.assertEqual(movement.movement_type, MovementType.OPENING)

    def test_untracked_product_rejected(self):
        self.product.track_stock = False
        self.product.save(update_fields=["track_stock", "updated_at"])
        with self.assertRaises(StockError) as cm:
            self._call()
        self.assertEqual(cm.exception.code, STOCK_NOT_TRACKED)

    def test_backdated_opening_accepted(self):
        movement, _ = self._call(movement_date=date(2025, 6, 1))
        self.assertEqual(movement.movement_date, date(2025, 6, 1))
