"""Database tests for parties Broker model and service behaviour."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from apps.parties.models import Broker
from apps.parties.services import BrokerService

pytestmark = pytest.mark.db


@pytest.fixture
def broker_payload():
    return {
        "name": "Rao Broking",
        "phone": "+91 98765 43210",
        "address": "123 Main Street",
        "default_commission_percent": Decimal("10.00"),
        "joined_on": date(2026, 1, 15),
        "notes": "Test broker",
        "is_active": True,
    }


class _FakeRequest:
    user = None
    META = {}


class _FakeSerializer:
    def __init__(self, instance):
        self.instance = instance
        self.validated_data = {
            "name": instance.name,
            "phone": instance.phone,
            "notes": instance.notes,
        }

    def save(self):
        return self.instance


def test_create_broker_sets_defaults_and_normalises(broker_payload):
    payload = dict(broker_payload)
    payload.pop("default_commission_percent", None)
    payload.pop("joined_on", None)
    broker = Broker.objects.create(**payload)
    assert broker.pk is not None
    assert broker.name == "Rao Broking"
    assert broker.phone == "9876543210"
    assert broker.default_commission_percent == Decimal("10.00")
    assert broker.is_active


def test_default_commission_percent_defaults_to_ten():
    broker = Broker.objects.create(name="Plain", phone="9876543210")
    assert broker.default_commission_percent == Decimal("10.00")


def test_create_broker_with_all_fields(broker_payload):
    broker = Broker.objects.create(**broker_payload)
    assert broker.default_commission_percent == Decimal("10.00")
    assert broker.joined_on == date(2026, 1, 15)
    assert broker.notes == "Test broker"


def test_service_create_update_deactivate_activate(broker_payload):
    broker = Broker.objects.create(
        name="Rao Broking", phone="9876543210", notes="original", is_active=True
    )
    serializer = _FakeSerializer(broker)
    created = BrokerService.create_broker(serializer, _FakeRequest())
    assert created.pk == broker.pk
    assert created.is_active

    update_serializer = type(
        "S", (), {"validated_data": {"phone": "9876543212", "notes": "updated"}}
    )()
    updated = BrokerService.update_broker(broker, update_serializer, _FakeRequest())
    broker.refresh_from_db()
    assert broker.phone == "9876543212"
    assert broker.notes == "updated"
    assert updated.pk == broker.pk

    deactivated = BrokerService.deactivate_broker(broker, _FakeRequest())
    assert not deactivated.is_active
    broker.refresh_from_db()
    assert not broker.is_active

    # Repeat deactivate is a no-op
    BrokerService.deactivate_broker(broker, _FakeRequest())
    broker.refresh_from_db()
    assert not broker.is_active

    activated = BrokerService.activate_broker(broker, _FakeRequest())
    assert activated.is_active
    broker.refresh_from_db()
    assert broker.is_active


def test_commission_percent_below_zero_rejected(broker_payload):
    payload = dict(broker_payload)
    payload["default_commission_percent"] = Decimal("-1.00")
    with pytest.raises(IntegrityError):
        Broker.objects.create(**payload)


def test_commission_percent_above_hundred_rejected(broker_payload):
    payload = dict(broker_payload)
    payload["default_commission_percent"] = Decimal("101.00")
    with pytest.raises(IntegrityError):
        Broker.objects.create(**payload)


def test_instance_delete_raises_validation_error(broker_payload):
    broker = Broker.objects.create(**broker_payload)
    with pytest.raises(ValidationError):
        broker.delete()
    assert Broker.objects.filter(pk=broker.pk).exists()


def test_queryset_delete_raises_validation_error(broker_payload):
    Broker.objects.create(**broker_payload)
    with pytest.raises(ValidationError):
        Broker.objects.all().delete()
    assert Broker.objects.count() == 1


def test_search_fields_indexed():
    Broker.objects.create(name="Alpha", phone="9876543210")
    Broker.objects.create(name="Beta", phone="9876543211")
    qs = Broker.objects.filter(phone__icontains="987654321")
    assert qs.count() == 2
