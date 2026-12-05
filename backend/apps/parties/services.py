"""Services for parties app: Customer and Broker write operations with audit."""

from django.db import transaction

from apps.core.services import AuditService
from apps.parties.models import Broker, Customer


def _actor(request):
    return getattr(request, "user", None) if request else None


def _customer_snapshot(instance: Customer) -> dict:
    return {
        "name": instance.name,
        "phone": instance.phone,
        "alt_phone": instance.alt_phone,
        "address": instance.address,
        "city": instance.city,
        "state": instance.state,
        "state_code": instance.state_code,
        "gstin": instance.gstin,
        "opening_balance": str(instance.opening_balance),
        "notes": instance.notes,
        "is_active": instance.is_active,
    }


def gstin_state_code_warning(gstin, state_code) -> str | None:
    """Return a warning message when the GSTIN state code disagrees with state_code.

    Pure function: no database access. Returns None when there is no mismatch
    (or when either value is missing). The first two characters of a GSTIN are
    the state code.
    """
    if not gstin or not state_code:
        return None
    gstin = "".join(str(gstin).upper().split())
    if len(gstin) < 2:
        return None
    if gstin[:2] != str(state_code).strip().upper():
        return "GSTIN state code does not match the selected state code."
    return None


def _broker_snapshot(instance: Broker) -> dict:
    return {
        "name": instance.name,
        "phone": instance.phone,
        "address": instance.address,
        "default_commission_percent": str(instance.default_commission_percent),
        "joined_on": instance.joined_on.isoformat() if instance.joined_on else None,
        "notes": instance.notes,
        "is_active": instance.is_active,
    }


class CustomerService:
    """Write operations for Customer with audit entries in the same transaction."""

    AUDIT_FIELDS = [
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
    ]

    @classmethod
    def create_customer(cls, serializer, request):
        """Create a customer and record customer.created audit entry."""
        with transaction.atomic():
            instance = serializer.save()
            AuditService.record(
                action="customer.created",
                entity_type="Customer",
                entity_id=str(instance.pk),
                summary=f"Customer created: {instance.name}",
                before=None,
                after=_customer_snapshot(instance),
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def update_customer(cls, instance, serializer, request):
        """Update a customer; record customer.updated only if something changed."""
        validated_data = serializer.validated_data or {}
        if not validated_data:
            return instance

        before = {field: getattr(instance, field) for field in validated_data.keys()}
        with transaction.atomic():
            for field, value in validated_data.items():
                setattr(instance, field, value)
            update_fields = sorted(set(validated_data) | {"updated_at"})
            instance.save(update_fields=update_fields)
            after = {field: getattr(instance, field) for field in validated_data.keys()}
            if before == after:
                return instance
            AuditService.record(
                action="customer.updated",
                entity_type="Customer",
                entity_id=str(instance.pk),
                summary=f"Customer updated: {instance.name}",
                before=before,
                after=after,
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def deactivate_customer(cls, instance: Customer, request):
        """Deactivate a customer; repeat calls are no-ops without new audit entries."""
        if not instance.is_active:
            return instance
        before = {"is_active": instance.is_active}
        with transaction.atomic():
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            AuditService.record(
                action="customer.deactivated",
                entity_type="Customer",
                entity_id=str(instance.pk),
                summary=f"Customer deactivated: {instance.name}",
                before=before,
                after={"is_active": False},
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def activate_customer(cls, instance: Customer, request):
        """Activate a customer; repeat calls are no-ops without new audit entries."""
        if instance.is_active:
            return instance
        before = {"is_active": instance.is_active}
        with transaction.atomic():
            instance.is_active = True
            instance.save(update_fields=["is_active", "updated_at"])
            AuditService.record(
                action="customer.activated",
                entity_type="Customer",
                entity_id=str(instance.pk),
                summary=f"Customer activated: {instance.name}",
                before=before,
                after={"is_active": True},
                request=request,
                actor=_actor(request),
            )
        return instance


class BrokerService:
    """Write operations for Broker with audit entries in the same transaction."""

    AUDIT_FIELDS = [
        "name",
        "phone",
        "address",
        "default_commission_percent",
        "joined_on",
        "notes",
        "is_active",
    ]

    @classmethod
    def create_broker(cls, serializer, request):
        """Create a broker and record broker.created audit entry."""
        with transaction.atomic():
            instance = serializer.save()
            AuditService.record(
                action="broker.created",
                entity_type="Broker",
                entity_id=str(instance.pk),
                summary=f"Broker created: {instance.name}",
                before=None,
                after=_broker_snapshot(instance),
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def update_broker(cls, instance, serializer, request):
        """Update a broker; record broker.updated only if something changed."""
        validated_data = serializer.validated_data or {}
        if not validated_data:
            return instance

        before = {field: getattr(instance, field) for field in validated_data.keys()}
        with transaction.atomic():
            for field, value in validated_data.items():
                setattr(instance, field, value)
            update_fields = sorted(set(validated_data) | {"updated_at"})
            instance.save(update_fields=update_fields)
            after = {field: getattr(instance, field) for field in validated_data.keys()}
            if before == after:
                return instance
            AuditService.record(
                action="broker.updated",
                entity_type="Broker",
                entity_id=str(instance.pk),
                summary=f"Broker updated: {instance.name}",
                before=before,
                after=after,
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def deactivate_broker(cls, instance: Broker, request):
        """Deactivate a broker; repeat calls are no-ops without new audit entries."""
        if not instance.is_active:
            return instance
        before = {"is_active": instance.is_active}
        with transaction.atomic():
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            AuditService.record(
                action="broker.deactivated",
                entity_type="Broker",
                entity_id=str(instance.pk),
                summary=f"Broker deactivated: {instance.name}",
                before=before,
                after={"is_active": False},
                request=request,
                actor=_actor(request),
            )
        return instance

    @classmethod
    def activate_broker(cls, instance: Broker, request):
        """Activate a broker; repeat calls are no-ops without new audit entries."""
        if instance.is_active:
            return instance
        before = {"is_active": instance.is_active}
        with transaction.atomic():
            instance.is_active = True
            instance.save(update_fields=["is_active", "updated_at"])
            AuditService.record(
                action="broker.activated",
                entity_type="Broker",
                entity_id=str(instance.pk),
                summary=f"Broker activated: {instance.name}",
                before=before,
                after={"is_active": True},
                request=request,
                actor=_actor(request),
            )
        return instance
