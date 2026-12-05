"""Serializers for parties app: Customer."""

from common.validators import validate_gstin, validate_phone
from rest_framework import serializers

from apps.parties.models import Customer
from apps.parties.services import gstin_state_code_warning


class CustomerSerializer(serializers.ModelSerializer):
    """Serializer for Customer - create and update."""

    gstin_state_code_warning = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "name",
            "phone",
            "alt_phone",
            "address",
            "city",
            "state",
            "state_code",
            "gstin",
            "opening_balance",
            "notes",
            "is_active",
            "gstin_state_code_warning",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "gstin_state_code_warning", "created_at", "updated_at"]

    def get_gstin_state_code_warning(self, obj) -> str | None:
        return gstin_state_code_warning(obj.gstin, obj.state_code)

    def validate_name(self, value):
        value = " ".join(str(value).split())
        if not value:
            raise serializers.ValidationError("Customer name is required.")
        return value

    def validate_phone(self, value):
        return validate_phone(value)

    def validate_alt_phone(self, value):
        if value is None:
            return value
        return validate_phone(value)

    def validate_gstin(self, value):
        return validate_gstin(value)

    def validate_opening_balance(self, value):
        if value is None:
            return value
        if value < 0:
            raise serializers.ValidationError("Opening balance cannot be negative.")
        return value

    def validate(self, attrs):
        # Field-level validators (phone, GSTIN, opening_balance) run automatically
        # via DRF and are converted to the standard error format by the
        # custom exception handler. No extra work needed here.
        return attrs
