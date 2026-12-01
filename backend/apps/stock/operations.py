"""Stock write operations exposed by the stock API (T-303 Part A).

The only public entry point is :func:`record_opening_stock`. It never writes
product stock fields directly - all stock mutations go through
:class:`~apps.stock.services.StockService` inside a row lock.
"""

from common.errors import OPENING_NOT_ALLOWED, VALIDATION_ERROR
from django.db import transaction

from apps.catalog.models import Product
from apps.catalog.services import has_stock_history
from apps.core.services import AuditService
from apps.stock.adjustment_rules import build_adjustment_reason
from apps.stock.exceptions import StockError
from apps.stock.models import MovementType
from apps.stock.services import MovementRequest, StockService


def record_opening_stock(*, product_id, quantity, unit_cost, movement_date, request):
    """Record an opening stock movement for a product with no stock history.

    Steps:
    1. Lock the product row (``select_for_update``).
    2. Refuse if the product already has stock history (``OPENING_NOT_ALLOWED``).
    3. Delegate to ``StockService.apply_movement`` with an OPENING movement.
    4. If the service still refuses, re-check history (never match on message
       text): raise ``OPENING_NOT_ALLOWED`` if history exists, else re-raise.
    5. Write exactly one ``AuditService.record`` entry in the same transaction.

    Returns ``(movement, product_snapshot)`` where the snapshot is a dict with
    ``id``, ``product_code``, ``qty_on_hand``, ``avg_buying_price``,
    ``last_buying_price``.
    """
    with transaction.atomic():
        try:
            product = Product.objects.select_for_update().get(pk=product_id)
        except Product.DoesNotExist:
            raise StockError(
                VALIDATION_ERROR,
                "Unknown product",
                fields={"product": str(product_id)},
            ) from None
        before_qty = product.qty_on_hand
        before_avg = product.avg_buying_price
        if has_stock_history(product) or product.qty_on_hand != 0:
            raise StockError(
                OPENING_NOT_ALLOWED,
                (
                    f"Opening stock not allowed for {product.product_code}: "
                    "the product already has stock or stock movements"
                ),
                fields={"product_id": str(product_id), "product_code": product.product_code},
            )
        try:
            movement = StockService.apply_movement(
                MovementRequest(
                    product_id=product.id,
                    movement_type=MovementType.OPENING,
                    quantity=quantity,
                    movement_date=movement_date,
                    unit_cost=unit_cost,
                    reference_type="opening",
                    reference_id=str(product.id),
                    reason="",
                )
            )
        except StockError:
            # The service may still refuse (e.g. a concurrent movement committed
            # while we were validating). Re-check history rather than matching
            # on message text.
            if has_stock_history(product):
                raise StockError(
                    OPENING_NOT_ALLOWED,
                    (
                        f"Opening stock not allowed for {product.product_code}: "
                        "the product already has stock or stock movements"
                    ),
                    fields={"product_id": str(product_id), "product_code": product.product_code},
                ) from None
            raise
        # Cache product details on the movement so the serializer can render
        # product_code / display_name without an extra product-row query.
        movement._product_code = product.product_code
        movement._display_name = product.display_name(include_company=False)
        # After-values come straight from the movement StockService just wrote;
        # this avoids reloading the product row (and any update_fields-style
        # string constants) outside StockService. last_buying_price is untouched
        # by an opening, so the in-memory value is still accurate.
        after_qty = movement.qty_after
        after_avg = movement.avg_cost_after
        AuditService.record(
            action="stock.opening_recorded",
            entity_type="product",
            entity_id=str(product.id),
            summary=(
                f"Opening stock recorded for product {product.product_code}: "
                f"{quantity} x {unit_cost}"
            ),
            before={"qty_on_hand": before_qty, "avg_buying_price": before_avg},
            after={
                "qty_on_hand": after_qty,
                "avg_buying_price": after_avg,
                "movement_id": str(movement.id),
            },
            request=request,
        )
        snapshot = {
            "id": product.id,
            "product_code": product.product_code,
            "qty_on_hand": after_qty,
            "avg_buying_price": after_avg,
            "last_buying_price": product.last_buying_price,
        }
        return movement, snapshot


def record_adjustment(
    *,
    product_id,
    direction,
    quantity,
    reason_code,
    note,
    unit_cost,
    movement_date,
    request,
):
    """Record a stock adjustment (ADJ_IN / ADJ_OUT) for a product.

    Steps:
    1. Lock the product row (``select_for_update``).
    2. Delegate to ``StockService.apply_movement`` with an ADJ_IN or ADJ_OUT
       movement. The service enforces stock availability, fractional rules and
       ADJ_IN unit_cost rules.
    3. Write exactly one ``AuditService.record`` entry in the same transaction.

    Returns ``(movement, product_snapshot)`` where the snapshot is a dict with
    ``id``, ``product_code``, ``qty_on_hand``, ``avg_buying_price``,
    ``last_buying_price``.
    """
    movement_type = MovementType.ADJ_IN if direction == "IN" else MovementType.ADJ_OUT
    reason = build_adjustment_reason(reason_code, note)
    with transaction.atomic():
        try:
            product = Product.objects.select_for_update().get(pk=product_id)
        except Product.DoesNotExist:
            raise StockError(
                VALIDATION_ERROR,
                "Unknown product",
                fields={"product": str(product_id)},
            ) from None
        before_qty = product.qty_on_hand
        before_avg = product.avg_buying_price
        try:
            movement = StockService.apply_movement(
                MovementRequest(
                    product_id=product.id,
                    movement_type=movement_type,
                    quantity=quantity,
                    movement_date=movement_date,
                    unit_cost=unit_cost,
                    reference_type="adjustment",
                    reference_id=str(product.id),
                    reason=reason,
                )
            )
        except StockError:
            raise
        movement._product_code = product.product_code
        movement._display_name = product.display_name(include_company=False)
        after_qty = movement.qty_after
        after_avg = movement.avg_cost_after
        AuditService.record(
            action="stock.adjustment_recorded",
            entity_type="product",
            entity_id=str(product.id),
            summary=(
                f"Stock adjustment recorded for product {product.product_code}: "
                f"{direction} {quantity} {reason}"
            ),
            before={"qty_on_hand": before_qty, "avg_buying_price": before_avg},
            after={
                "qty_on_hand": after_qty,
                "avg_buying_price": after_avg,
                "movement_id": str(movement.id),
                "direction": direction,
                "reason": reason,
            },
            request=request,
        )
        snapshot = {
            "id": product.id,
            "product_code": product.product_code,
            "qty_on_hand": after_qty,
            "avg_buying_price": after_avg,
            "last_buying_price": product.last_buying_price,
        }
        return movement, snapshot
