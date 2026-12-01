"""Serializers for the stock app: opening stock request and movement read views."""

from datetime import date, datetime
from decimal import InvalidOperation
from zoneinfo import ZoneInfo

from common.errors import FUTURE_DATE_NOT_ALLOWED
from common.money import D
from rest_framework import serializers

_KOLKATA = ZoneInfo("Asia/Kolkata")


def _today_kolkata() -> date:
    """Current shop date in Asia/Kolkata (the shop's timezone)."""
    return datetime.now(_KOLKATA).date()


class OpeningRequestSerializer(serializers.Serializer):
    """Request validator for POST /api/v1/stock/opening/.

    Quantities and unit costs are accepted as JSON strings only - a JSON
    number is rejected with a clear message so no float ever enters the
    stock engine.
    """

    product = serializers.IntegerField()
    quantity = serializers.CharField()
    unit_cost = serializers.CharField()
    movement_date = serializers.DateField(required=False)

    def _validate_decimal_field(
        self, value: str, *, field: str, zero_allowed: bool, max_decimals: int
    ):
        # Reject non-string input (JSON numbers) based on the raw parsed value
        # so a JSON number is never coerced into a string and accepted.
        if not isinstance(self.initial_data.get(field), str):
            raise serializers.ValidationError(f"{field} must be sent as a JSON string")
        if not isinstance(value, str):
            raise serializers.ValidationError(f"{field} must be sent as a JSON string")
        text = value.strip()
        if text == "":
            raise serializers.ValidationError(f"{field} is required")
        try:
            decimal_value = D(text)
        except (TypeError, ValueError, InvalidOperation):
            raise serializers.ValidationError(f"{field} must be a valid decimal number") from None
        if zero_allowed:
            if decimal_value < 0:
                raise serializers.ValidationError(f"{field} must be zero or more")
        else:
            if decimal_value <= 0:
                raise serializers.ValidationError(f"{field} must be greater than zero")
        if decimal_value.as_tuple().exponent < -max_decimals:
            raise serializers.ValidationError(
                f"{field} must have at most {max_decimals} decimal places"
            )
        return decimal_value

    def validate_quantity(self, value):
        return self._validate_decimal_field(
            value, field="quantity", zero_allowed=False, max_decimals=3
        )

    def validate_unit_cost(self, value):
        return self._validate_decimal_field(
            value, field="unit_cost", zero_allowed=True, max_decimals=4
        )

    def validate_movement_date(self, value):
        if value is not None and value > _today_kolkata():
            raise serializers.ValidationError(
                "Future dates are not allowed", code=FUTURE_DATE_NOT_ALLOWED
            )
        return value

    def validate(self, attrs):
        if attrs.get("movement_date") is None:
            attrs["movement_date"] = _today_kolkata()
        return attrs


class MovementSerializer(serializers.Serializer):
    """Read-only representation of a StockMovement. Decimals rendered as strings."""

    id = serializers.IntegerField(read_only=True)
    product = serializers.IntegerField(read_only=True, source="product_id")
    product_code = serializers.SerializerMethodField(read_only=True)
    display_name = serializers.SerializerMethodField(read_only=True)
    movement_type = serializers.CharField(read_only=True)
    quantity = serializers.SerializerMethodField(read_only=True)
    unit_cost = serializers.SerializerMethodField(read_only=True)
    qty_after = serializers.SerializerMethodField(read_only=True)
    avg_cost_after = serializers.SerializerMethodField(read_only=True)
    reference_type = serializers.CharField(read_only=True)
    reference_id = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    movement_date = serializers.DateField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)

    def get_display_name(self, obj):
        return getattr(obj, "_display_name", None) or obj.product.display_name(
            include_company=False
        )

    def get_product_code(self, obj):
        return getattr(obj, "_product_code", None) or obj.product.product_code

    def get_quantity(self, obj):
        return str(obj.quantity) if obj.quantity is not None else None

    def get_unit_cost(self, obj):
        return str(obj.unit_cost) if obj.unit_cost is not None else None

    def get_qty_after(self, obj):
        return str(obj.qty_after) if obj.qty_after is not None else None

    def get_avg_cost_after(self, obj):
        return str(obj.avg_cost_after) if obj.avg_cost_after is not None else None


class ProductStockSnapshotSerializer(serializers.Serializer):
    """Read-only product stock snapshot. Decimals rendered as strings, null stays null."""

    id = serializers.SerializerMethodField(read_only=True)
    product_code = serializers.SerializerMethodField(read_only=True)
    qty_on_hand = serializers.SerializerMethodField(read_only=True)
    avg_buying_price = serializers.SerializerMethodField(read_only=True)
    last_buying_price = serializers.SerializerMethodField(read_only=True)

    def get_id(self, obj):
        return obj["id"]

    def get_product_code(self, obj):
        return obj["product_code"]

    def get_qty_on_hand(self, obj):
        return str(obj["qty_on_hand"]) if obj["qty_on_hand"] is not None else None

    def get_avg_buying_price(self, obj):
        return str(obj["avg_buying_price"]) if obj["avg_buying_price"] is not None else None

    def get_last_buying_price(self, obj):
        return str(obj["last_buying_price"]) if obj["last_buying_price"] is not None else None
