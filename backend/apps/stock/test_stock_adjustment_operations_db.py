"""DB tests for record_adjustment (operations layer)."""

from datetime import date
from decimal import Decimal

import pytest
from testsupport.factories import ensure_seed_data, give_opening_stock, make_product

from apps.catalog.services import has_stock_history
from apps.core.models import AuditLog
from apps.stock.exceptions import StockError
from apps.stock.models import StockMovement
from apps.stock.operations import record_adjustment
from apps.stock.selectors import verify_product_ledger

pytestmark = pytest.mark.db

MOVEMENT_DATE = date(2026, 2, 1)


def _adjust(
    product,
    direction="OUT",
    quantity=Decimal("3"),
    reason_code="DAMAGE",
    note=None,
    unit_cost=None,
    movement_date=MOVEMENT_DATE,
):
    return record_adjustment(
        product_id=product.id,
        direction=direction,
        quantity=quantity,
        reason_code=reason_code,
        note=note,
        unit_cost=unit_cost,
        movement_date=movement_date,
        request=None,
    )


def _adjust_direct(product_id):
    return record_adjustment(
        product_id=product_id,
        direction="OUT",
        quantity=Decimal("3"),
        reason_code="DAMAGE",
        note=None,
        unit_cost=None,
        movement_date=MOVEMENT_DATE,
        request=None,
    )


def test_out_reduces_quantity_avg_unchanged():
    ensure_seed_data()
    product = make_product(product_code="OP-1")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()

    movement, snapshot = _adjust(product)

    assert movement.movement_type == "ADJ_OUT"
    assert movement.quantity == Decimal("-3")
    assert movement.qty_after == Decimal("7.000")
    assert movement.unit_cost == Decimal("100.0000")
    assert movement.avg_cost_after == Decimal("100.0000")
    assert movement.reason == "DAMAGE"
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("7.000")
    assert product.avg_buying_price == Decimal("100.0000")
    assert StockMovement.objects.count() == movements_before + 1
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before + 1


def test_in_with_avg_leaves_avg_unchanged():
    ensure_seed_data()
    product = make_product(product_code="OP-2")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))

    movement, _ = _adjust(
        product, direction="IN", quantity=Decimal("5"), reason_code="FOUND", unit_cost=None
    )

    assert movement.quantity == Decimal("5.000")
    assert movement.qty_after == Decimal("15.000")
    assert movement.unit_cost == Decimal("100.0000")
    assert movement.avg_cost_after == Decimal("100.0000")
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("15.000")
    assert product.avg_buying_price == Decimal("100.0000")


def test_in_no_avg_requires_unit_cost():
    ensure_seed_data()
    product = make_product(product_code="OP-3")  # no stock, average is None
    with pytest.raises(StockError) as excinfo:
        _adjust(product, direction="IN", quantity=Decimal("5"), reason_code="FOUND", unit_cost=None)
    assert excinfo.value.code == "VALIDATION_ERROR"
    assert "unit_cost" in excinfo.value.fields

    movement, _ = _adjust(
        product, direction="IN", quantity=Decimal("5"), reason_code="FOUND", unit_cost=Decimal("50")
    )
    assert movement.avg_cost_after == Decimal("50.0000")
    product.refresh_from_db()
    assert product.avg_buying_price == Decimal("50.0000")


def test_in_unit_cost_refused_when_average_exists():
    ensure_seed_data()
    product = make_product(product_code="OP-4")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    with pytest.raises(StockError) as excinfo:
        _adjust(
            product,
            direction="IN",
            quantity=Decimal("5"),
            reason_code="FOUND",
            unit_cost=Decimal("200"),
        )
    assert excinfo.value.code == "VALIDATION_ERROR"
    assert "unit_cost" in excinfo.value.fields
    assert StockMovement.objects.filter(product=product).count() == 1  # only the opening


def test_audit_before_and_after_with_direction_and_reason():
    ensure_seed_data()
    product = make_product(product_code="OP-5")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))

    _adjust(product, direction="OUT", quantity=Decimal("3"), reason_code="DAMAGE", note="leaky tin")

    audit = AuditLog.objects.filter(action="stock.adjustment_recorded").latest("id")
    assert audit.entity_type == "product"
    assert audit.entity_id == str(product.id)
    assert "qty_on_hand" in audit.before_json and "avg_buying_price" in audit.before_json
    assert audit.after_json["qty_on_hand"] == "7.000"
    assert audit.after_json["avg_buying_price"] == "100.0000"
    assert audit.after_json["direction"] == "OUT"
    assert audit.after_json["reason"] == "DAMAGE: leaky tin"
    assert "movement_id" in audit.after_json


def test_audit_rolls_back_with_failed_service():
    ensure_seed_data()
    product = make_product(product_code="OP-6")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    movements_before = StockMovement.objects.count()
    audits_before = AuditLog.objects.filter(action="stock.adjustment_recorded").count()

    with pytest.raises(StockError) as excinfo:
        _adjust(product, direction="OUT", quantity=Decimal("10"), reason_code="DAMAGE")
    assert excinfo.value.code == "INSUFFICIENT_STOCK"

    assert StockMovement.objects.count() == movements_before
    assert AuditLog.objects.filter(action="stock.adjustment_recorded").count() == audits_before
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("2.000")


def test_insufficient_stock_writes_nothing():
    ensure_seed_data()
    product = make_product(product_code="OP-7")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    movements_before = StockMovement.objects.filter(product=product).count()
    with pytest.raises(StockError) as excinfo:
        _adjust(product, direction="OUT", quantity=Decimal("10"), reason_code="DAMAGE")
    assert excinfo.value.code == "INSUFFICIENT_STOCK"
    assert excinfo.value.fields["product_code"] == product.product_code
    assert StockMovement.objects.filter(product=product).count() == movements_before


def test_untracked_refused():
    ensure_seed_data()
    product = make_product(product_code="OP-8", track_stock=False)
    with pytest.raises(StockError) as excinfo:
        _adjust(product, direction="OUT", quantity=Decimal("3"), reason_code="DAMAGE")
    assert excinfo.value.code == "STOCK_NOT_TRACKED"
    assert StockMovement.objects.filter(product=product).count() == 0


def test_inactive_product_allowed():
    ensure_seed_data()
    product = make_product(product_code="OP-9", is_active=False)
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    movement, _ = _adjust(product, direction="OUT", quantity=Decimal("3"), reason_code="DAMAGE")
    assert movement.quantity == Decimal("-3.000")
    product.refresh_from_db()
    assert product.qty_on_hand == Decimal("7.000")
    assert verify_product_ledger(product.id).ok


def test_backdated_date_accepted():
    ensure_seed_data()
    product = make_product(product_code="OP-10")
    movement, _ = _adjust(
        product,
        direction="IN",
        quantity=Decimal("5"),
        reason_code="FOUND",
        unit_cost=Decimal("50"),
        movement_date=date(2026, 1, 1),
    )
    assert movement.movement_date == date(2026, 1, 1)


def test_has_stock_history_true_afterwards():
    ensure_seed_data()
    product = make_product(product_code="OP-11")
    assert not has_stock_history(product)
    _adjust(
        product, direction="IN", quantity=Decimal("5"), reason_code="FOUND", unit_cost=Decimal("50")
    )
    assert has_stock_history(product)


def test_unknown_product_validation_error_on_field_product():
    ensure_seed_data()
    with pytest.raises(StockError) as excinfo:
        _adjust_direct(999999)
    assert excinfo.value.code == "VALIDATION_ERROR"
    assert "product" in excinfo.value.fields
