from decimal import Decimal

import pytest
from common.errors import (
    PACK_CHANGE_NOT_ALLOWED,
)
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.utils import IntegrityError
from django.test import TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.legacy_stock import (
    ADJ_IN,
    ADJ_OUT,
    CANCEL_REVERSAL,
    OPENING,
    PURCHASE,
    PURCHASE_RETURN,
    SALE,
    SALE_RETURN,
    TODAY,
    User,
    _movement,
    _product,
    _settings,
)

from apps.catalog.services import has_stock_history
from apps.stock.models import StockMovement
from apps.stock.services import StockService

pytestmark = pytest.mark.db


class TestStockMovementModel(TestCase):
    """Model fields, indexes and check constraints."""

    def test_create_valid_movement(self):
        product = _product()
        movement = StockMovement.objects.create(
            product=product,
            movement_type=OPENING,
            quantity=Decimal("5.000"),
            unit_cost=Decimal("100.0000"),
            qty_after=Decimal("5.000"),
            avg_cost_after=Decimal("100.0000"),
            movement_date=TODAY,
        )
        self.assertIsNotNone(movement.id)
        self.assertEqual(movement.quantity, Decimal("5.000"))
        self.assertEqual(movement.unit_cost, Decimal("100.0000"))
        self.assertEqual(movement.qty_after, Decimal("5.000"))
        self.assertEqual(movement.avg_cost_after, Decimal("100.0000"))
        self.assertIsNotNone(movement.created_at)

    def _bulk_create_expect_integrity_error(self, movements):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StockMovement.objects.bulk_create(movements)

    def test_quantity_nonzero_constraint(self):
        product = _product()
        self._bulk_create_expect_integrity_error(
            [
                StockMovement(
                    product=product,
                    movement_type=SALE,
                    quantity=Decimal("0"),
                    qty_after=Decimal("0"),
                    movement_date=TODAY,
                ),
            ]
        )

    def test_sign_rule_inflow_positive(self):
        product = _product()
        for movement_type in (OPENING, PURCHASE, SALE_RETURN, ADJ_IN, CANCEL_REVERSAL):
            with self.subTest(movement_type=movement_type):
                self._bulk_create_expect_integrity_error(
                    [
                        StockMovement(
                            product=product,
                            movement_type=movement_type,
                            quantity=Decimal("-1"),
                            qty_after=Decimal("0"),
                            movement_date=TODAY,
                        ),
                    ]
                )

    def test_sign_rule_outflow_negative(self):
        product = _product()
        for movement_type in (SALE, PURCHASE_RETURN, ADJ_OUT):
            with self.subTest(movement_type=movement_type):
                self._bulk_create_expect_integrity_error(
                    [
                        StockMovement(
                            product=product,
                            movement_type=movement_type,
                            quantity=Decimal("1"),
                            qty_after=Decimal("0"),
                            movement_date=TODAY,
                        ),
                    ]
                )

    def test_unit_cost_must_be_null_or_non_negative(self):
        product = _product()
        self._bulk_create_expect_integrity_error(
            [
                StockMovement(
                    product=product,
                    movement_type=OPENING,
                    quantity=Decimal("1"),
                    unit_cost=Decimal("-1"),
                    qty_after=Decimal("1"),
                    movement_date=TODAY,
                ),
            ]
        )

    def test_avg_cost_after_must_be_null_or_non_negative(self):
        product = _product()
        self._bulk_create_expect_integrity_error(
            [
                StockMovement(
                    product=product,
                    movement_type=OPENING,
                    quantity=Decimal("1"),
                    unit_cost=Decimal("1"),
                    qty_after=Decimal("1"),
                    avg_cost_after=Decimal("-1"),
                    movement_date=TODAY,
                ),
            ]
        )

    def test_movement_type_must_be_allowed(self):
        product = _product()
        with self.assertRaises(IntegrityError):
            StockMovement.objects.bulk_create(
                [
                    StockMovement(
                        product=product,
                        movement_type="BOGUS",
                        quantity=Decimal("1"),
                        qty_after=Decimal("1"),
                        movement_date=TODAY,
                    ),
                ]
            )

    def test_boundary_values_accepted(self):
        product = _product()
        StockMovement.objects.bulk_create(
            [
                StockMovement(
                    product=product,
                    movement_type=OPENING,
                    quantity=Decimal("0.001"),
                    unit_cost=Decimal("0"),
                    qty_after=Decimal("0.001"),
                    avg_cost_after=Decimal("0"),
                    movement_date=TODAY,
                ),
                StockMovement(
                    product=product,
                    movement_type=SALE,
                    quantity=Decimal("-0.001"),
                    unit_cost=None,
                    qty_after=Decimal("0"),
                    avg_cost_after=None,
                    movement_date=TODAY,
                ),
            ]
        )
        self.assertEqual(StockMovement.objects.count(), 2)

    def test_indexes_exist(self):
        index_fields = [tuple(idx.fields) for idx in StockMovement._meta.indexes]
        self.assertIn(("product", "movement_date"), index_fields)
        self.assertIn(("product", "id"), index_fields)
        self.assertIn(("reference_type", "reference_id"), index_fields)
        self.assertIn(("movement_date",), index_fields)


class TestHasStockHistoryWithMovement(TestCase):
    """has_stock_history must see StockMovement rows."""

    def test_true_when_movement_exists_even_with_zero_quantity_and_null_average(self):
        _settings(allow_negative_stock=True)
        product = _product(product_code="HS-1")
        self.assertFalse(has_stock_history(product))
        with transaction.atomic():
            StockService.apply_movement(_movement(product.id, SALE, Decimal("1"), TODAY))
        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("-1.000"))
        self.assertIsNone(product.avg_buying_price)
        self.assertTrue(has_stock_history(product))

    def test_true_after_opening_and_sale_to_zero(self):
        product = _product(product_code="HS-2")
        with transaction.atomic():
            StockService.apply_movement(
                _movement(product.id, OPENING, Decimal("5"), TODAY, unit_cost=Decimal("100"))
            )
            StockService.apply_movement(_movement(product.id, SALE, Decimal("5"), TODAY))
        product.refresh_from_db()
        self.assertEqual(product.qty_on_hand, Decimal("0"))
        self.assertEqual(product.avg_buying_price, Decimal("100.0000"))
        self.assertTrue(has_stock_history(product))

    def test_pack_change_refused_through_api_after_movement(self):
        _settings(allow_negative_stock=True)
        product = _product(product_code="HS-3")
        with transaction.atomic():
            StockService.apply_movement(_movement(product.id, SALE, Decimal("1"), TODAY))
        client = APIClient()
        user = User.objects.create_user(username="owner", password="SecurePass123!")
        client.force_authenticate(user)
        url = f"/api/v1/products/{product.id}/"
        response = client.patch(url, {"pack_size": "10"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        data = response.json()
        self.assertEqual(data["code"], PACK_CHANGE_NOT_ALLOWED)
        self.assertIn("pack_size", data["fields"])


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
