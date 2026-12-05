"""Serializers for parties app: Customer and Broker."""

from common.validators import validate_gstin, validate_phone
from rest_framework import serializers

from apps.core.models import AppSettings
from apps.parties.models import Broker, Customer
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


class BrokerSerializer(serializers.ModelSerializer):
    """Serializer for Broker - create and update."""

    default_commission_percent = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )

    class Meta:
        model = Broker
        fields = [
            "id",
            "name",
            "phone",
            "address",
            "default_commission_percent",
            "joined_on",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        value = " ".join(str(value).split())
        if not value:
            raise serializers.ValidationError("Broker name is required.")
        return value

    def validate_phone(self, value):
        return validate_phone(value)

    def validate_default_commission_percent(self, value):
        # On update (self.instance is not None), explicit null is rejected
        # with a field-level error instead of falling through to the DB
        # check constraint / IntegrityError.
        if self.instance is not None and value is None:
            raise serializers.ValidationError(
                "default_commission_percent cannot be null on update."
            )
        if value is not None and (value < 0 or value > 100):
            raise serializers.ValidationError("Commission percent must be between 0 and 100.")
        return value

    def create(self, validated_data):
        # Resolve omitted or null default_commission_percent from AppSettings
        # so the model's hardcoded default (10.00) is not silently injected
        # by DRF before the service runs.
        if validated_data.get("default_commission_percent") is None:
            validated_data["default_commission_percent"] = (
                AppSettings.get_settings().commission_default_percent
            )
        return super().create(validated_data)

    def validate(self, attrs):
        # Field-level validators (phone, default_commission_percent) run
        # automatically via DRF and are converted to the standard error
        # format by the custom exception handler. No extra work needed here.
        return attrs
