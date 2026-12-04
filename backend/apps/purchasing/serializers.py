"""Serializers for the purchasing app (T-402).

Quantities and prices are accepted as JSON strings only (never floats), matching
the stock API convention, so no float ever enters the purchase or stock engine.
"""

import re
from decimal import InvalidOperation

from common.errors import VALIDATION_ERROR
from common.money import D
from rest_framework import serializers

from apps.catalog.models import Company, Product
from apps.purchasing.models import (
    CompanyPayment,
    Purchase,
    PurchaseItem,
    PurchaseReturn,
    PurchaseReturnItem,
)

_DECIMAL_TEXT = re.compile(r"^[0-9]+(\.[0-9]+)?$")


def _parse_decimal_string(
    raw_value,
    value,
    *,
    field,
    zero_allowed,
    max_decimals,
    max_integer_digits=None,
):
    """Parse a strict plain-decimal string (no sign, exponent, NaN, Infinity)."""
    if not isinstance(raw_value, str) or not isinstance(value, str):
        raise serializers.ValidationError(f"{field} must be sent as a JSON string")
    text = value.strip()
    if text == "":
        raise serializers.ValidationError(f"{field} is required")
    if not _DECIMAL_TEXT.match(text):
        raise serializers.ValidationError(f"{field} must be a valid decimal number") from None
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
    if max_integer_digits is not None:
        integer_part = text.split(".", 1)[0]
        if len(integer_part) > max_integer_digits:
            raise serializers.ValidationError(f"{field} value too large") from None
    if decimal_value.as_tuple().exponent < -max_decimals:
        raise serializers.ValidationError(
            f"{field} must have at most {max_decimals} decimal places"
        )
    return decimal_value


class PurchaseItemRequestSerializer(serializers.Serializer):
    """Request validator for a single purchase line."""

    product_id = serializers.IntegerField()
    quantity = serializers.CharField()
    unit_price = serializers.CharField()
    gst_rate = serializers.CharField(required=False, allow_blank=True, default=None)
    itc_eligible = serializers.BooleanField(required=False, default=None)

    def validate_product_id(self, value):
        try:
            product = Product.objects.get(pk=value)
        except Product.DoesNotExist:
            raise serializers.ValidationError("Unknown product.", code=VALIDATION_ERROR) from None
        if not product.is_active:
            raise serializers.ValidationError("Product is not active.", code=VALIDATION_ERROR)
        return value

    def validate_quantity(self, value):
        return _parse_decimal_string(
            value,
            value,
            field="quantity",
            zero_allowed=False,
            max_decimals=3,
            max_integer_digits=7,
        )

    def validate_unit_price(self, value):
        return _parse_decimal_string(
            value,
            value,
            field="unit_price",
            zero_allowed=True,
            max_decimals=2,
            max_integer_digits=10,
        )

    def validate_gst_rate(self, value):
        if value is None or value == "":
            return None
        return _parse_decimal_string(
            value,
            value,
            field="gst_rate",
            zero_allowed=True,
            max_decimals=2,
        )


class PurchaseCreateSerializer(serializers.Serializer):
    """Request validator for POST /api/v1/purchases/."""

    company = serializers.IntegerField()
    supplier_invoice_no = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=100
    )
    supplier_state = serializers.CharField(max_length=100)
    purchase_date = serializers.DateField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = serializers.ListField(child=PurchaseItemRequestSerializer(), allow_empty=False)

    def validate_company(self, value):
        try:
            company = Company.objects.get(pk=value)
        except Company.DoesNotExist:
            raise serializers.ValidationError("Unknown company.", code=VALIDATION_ERROR) from None
        if not company.is_active:
            raise serializers.ValidationError("Company is not active.", code=VALIDATION_ERROR)
        return company

    def validate_items(self, value):
        # Raw-type check on the unparsed request data: quantities and prices
        # must be sent as JSON strings (never floats), matching the stock API
        # convention. ``self.initial_data`` holds the raw request body.
        raw_items = self.initial_data.get("items", [])
        if not isinstance(raw_items, list):
            raise serializers.ValidationError("items must be a list")
        product_ids = []
        for idx, raw_item in enumerate(raw_items):
            if not isinstance(raw_item, dict):
                raise serializers.ValidationError({"items": f"items[{idx}] must be an object"})
            for field in ("quantity", "unit_price"):
                if not isinstance(raw_item.get(field), str):
                    raise serializers.ValidationError(
                        {"items": f"items[{idx}].{field} must be sent as a JSON string"}
                    )
            raw_rate = raw_item.get("gst_rate")
            if raw_rate not in (None, "") and not isinstance(raw_rate, str):
                raise serializers.ValidationError(
                    {"items": f"items[{idx}].gst_rate must be sent as a JSON string"}
                )
            product_ids.append(raw_item.get("product_id"))
        if len(product_ids) != len(set(product_ids)):
            raise serializers.ValidationError(
                "Duplicate product in the same purchase is not allowed."
            )
        return value


class PurchaseItemSerializer(serializers.ModelSerializer):
    """Read-only representation of a purchase line. Decimals render as strings."""

    product_code = serializers.CharField(source="product.product_code", read_only=True)
    product_name = serializers.CharField(source="product.product_type", read_only=True)

    class Meta:
        model = PurchaseItem
        fields = [
            "id",
            "product",
            "product_code",
            "product_name",
            "quantity",
            "unit_price",
            "taxable_value",
            "gst_rate",
            "hsn_code",
            "cgst",
            "sgst",
            "igst",
            "gst_amount",
            "itc_eligible",
            "recoverable_gst",
            "non_recoverable_gst",
            "inventory_cost_total",
            "inventory_cost_per_unit",
            "line_total",
            "avg_before",
            "avg_after",
        ]
        read_only_fields = fields


class PurchaseSerializer(serializers.ModelSerializer):
    """Read-only representation of a purchase, with its lines."""

    company_name = serializers.CharField(source="company.name", read_only=True)
    items = PurchaseItemSerializer(many=True, read_only=True)

    class Meta:
        model = Purchase
        fields = [
            "id",
            "purchase_no",
            "company",
            "company_name",
            "supplier_invoice_no",
            "supplier_state",
            "purchase_date",
            "taxable_total",
            "cgst_total",
            "sgst_total",
            "igst_total",
            "gst_total",
            "recoverable_gst_total",
            "non_recoverable_gst_total",
            "grand_total",
            "paid_amount",
            "payment_status",
            "notes",
            "items",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class CompanyPaymentCreateSerializer(serializers.Serializer):
    """Request validator for POST /api/v1/companies/{id}/payments/.

    Amount is accepted as a JSON string only (never float), matching the stock
    and purchase API convention.
    """

    amount = serializers.CharField()
    payment_date = serializers.DateField()
    mode = serializers.ChoiceField(choices=["CASH", "UPI", "CARD", "BANK", "CHEQUE"])
    reference = serializers.CharField(required=False, allow_blank=True, default="", max_length=100)
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value):
        return _parse_decimal_string(
            value,
            value,
            field="amount",
            zero_allowed=False,
            max_decimals=2,
            max_integer_digits=10,
        )

    def validate(self, attrs):
        # Reject non-string amounts (floats/numbers must be sent as JSON
        # strings), matching the stock and purchase API convention.
        raw_amount = self.initial_data.get("amount")
        if not isinstance(raw_amount, str):
            raise serializers.ValidationError({"amount": "must be sent as a JSON string"})
        return attrs


class CompanyPaymentSerializer(serializers.ModelSerializer):
    """Read-only representation of a company payment allocation."""

    purchase_no = serializers.CharField(
        source="purchase.purchase_no", read_only=True, allow_null=True
    )
    company_name = serializers.CharField(source="company.name", read_only=True)

    class Meta:
        model = CompanyPayment
        fields = [
            "id",
            "company",
            "company_name",
            "purchase",
            "purchase_no",
            "amount",
            "payment_date",
            "mode",
            "reference",
            "note",
            "idempotency_key",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PurchaseReturnItemRequestSerializer(serializers.Serializer):
    """Request validator for a single purchase-return line."""

    product_id = serializers.IntegerField()
    quantity = serializers.CharField()
    purchase_item_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    unit_price = serializers.CharField(required=False, allow_blank=True, default=None)
    gst_rate = serializers.CharField(required=False, allow_blank=True, default=None)
    itc_eligible = serializers.BooleanField(required=False, default=None)

    def validate_product_id(self, value):
        try:
            product = Product.objects.get(pk=value)
        except Product.DoesNotExist:
            raise serializers.ValidationError("Unknown product.", code=VALIDATION_ERROR) from None
        if not product.is_active:
            raise serializers.ValidationError("Product is not active.", code=VALIDATION_ERROR)
        return value

    def validate_quantity(self, value):
        return _parse_decimal_string(
            value,
            value,
            field="quantity",
            zero_allowed=False,
            max_decimals=3,
            max_integer_digits=7,
        )

    def validate_unit_price(self, value):
        if value is None or value == "":
            return None
        return _parse_decimal_string(
            value,
            value,
            field="unit_price",
            zero_allowed=True,
            max_decimals=2,
            max_integer_digits=10,
        )

    def validate_gst_rate(self, value):
        if value is None or value == "":
            return None
        return _parse_decimal_string(
            value,
            value,
            field="gst_rate",
            zero_allowed=True,
            max_decimals=2,
        )


class PurchaseReturnCreateSerializer(serializers.Serializer):
    """Request validator for POST /api/v1/purchase-returns/."""

    company = serializers.IntegerField()
    return_date = serializers.DateField()
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    items = serializers.ListField(child=PurchaseReturnItemRequestSerializer(), allow_empty=False)

    def validate_company(self, value):
        try:
            company = Company.objects.get(pk=value)
        except Company.DoesNotExist:
            raise serializers.ValidationError("Unknown company.", code=VALIDATION_ERROR) from None
        if not company.is_active:
            raise serializers.ValidationError("Company is not active.", code=VALIDATION_ERROR)
        return company

    def validate_items(self, value):
        raw_items = self.initial_data.get("items", [])
        if not isinstance(raw_items, list):
            raise serializers.ValidationError("items must be a list")
        for idx, raw_item in enumerate(raw_items):
            if not isinstance(raw_item, dict):
                raise serializers.ValidationError({"items": f"items[{idx}] must be an object"})
            if not isinstance(raw_item.get("quantity"), str):
                raise serializers.ValidationError(
                    {"items": f"items[{idx}].quantity must be sent as a JSON string"}
                )
            raw_pi = raw_item.get("purchase_item_id")
            if isinstance(raw_pi, bool) or (raw_pi is not None and not isinstance(raw_pi, int)):
                raise serializers.ValidationError(
                    {"items": f"items[{idx}].purchase_item_id must be an integer"}
                )
            raw_up = raw_item.get("unit_price")
            if raw_up not in (None, "") and not isinstance(raw_up, str):
                raise serializers.ValidationError(
                    {"items": f"items[{idx}].unit_price must be sent as a JSON string"}
                )
            raw_rate = raw_item.get("gst_rate")
            if raw_rate not in (None, "") and not isinstance(raw_rate, str):
                raise serializers.ValidationError(
                    {"items": f"items[{idx}].gst_rate must be sent as a JSON string"}
                )
        return value


class PurchaseReturnItemSerializer(serializers.ModelSerializer):
    """Read-only representation of a purchase-return line. Decimals render as strings."""

    product_code = serializers.CharField(source="product.product_code", read_only=True)
    product_name = serializers.CharField(source="product.product_type", read_only=True)
    purchase_item_id = serializers.IntegerField(
        source="purchase_item.id", read_only=True, allow_null=True
    )

    class Meta:
        model = PurchaseReturnItem
        fields = [
            "id",
            "purchase_return",
            "product",
            "product_code",
            "product_name",
            "purchase_item_id",
            "quantity",
            "unit_price",
            "taxable_value",
            "gst_amount",
            "valuation_cost_per_unit",
            "line_total",
            "created_at",
        ]
        read_only_fields = fields


class PurchaseReturnSerializer(serializers.ModelSerializer):
    """Read-only representation of a purchase return, with its lines."""

    company_name = serializers.CharField(source="company.name", read_only=True)
    items = PurchaseReturnItemSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseReturn
        fields = [
            "id",
            "return_no",
            "company",
            "company_name",
            "purchase",
            "return_date",
            "reason",
            "taxable_total",
            "gst_total",
            "recoverable_gst_reversed",
            "non_recoverable_gst_reversed",
            "total",
            "notes",
            "items",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class CompanyLedgerSerializer(serializers.Serializer):
    """Read-only representation of GET /api/v1/companies/{id}/ledger/ (T-405).

    All money fields are strings quantized to 2 decimals (ROUND_HALF_UP).
    Company-wise sales and profit are not yet sourced from invoices (T-1102)
    and are reported as zero pending that work.
    """

    company = serializers.IntegerField(read_only=True)
    company_name = serializers.CharField(read_only=True)
    purchases_total = serializers.CharField(read_only=True)
    payments_total = serializers.CharField(read_only=True)
    purchase_returns_total = serializers.CharField(read_only=True)
    outstanding_dues = serializers.CharField(read_only=True)
    stock_units = serializers.CharField(read_only=True)
    stock_value = serializers.CharField(read_only=True)
    sales_total = serializers.CharField(read_only=True)
    gross_profit = serializers.CharField(read_only=True)
    profit_after_commission = serializers.CharField(read_only=True)
    net_profit = serializers.CharField(read_only=True)
    profit_complete = serializers.BooleanField(read_only=True)
