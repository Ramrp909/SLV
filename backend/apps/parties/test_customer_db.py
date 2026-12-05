"""Database tests for parties Customer model and service behaviour."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from apps.parties.models import Customer
from apps.parties.services import CustomerService

pytestmark = pytest.mark.db


@pytest.fixture
def customer_payload():
    return {
        "name": "Rao Paints",
        "phone": "+91 98765 43210",
        "alt_phone": "09876543211",
        "address": "123 Main Street",
        "city": "Pune",
        "state": "Maharashtra",
        "state_code": "MH",
        "gstin": "27AAPFU0939R1ZB",
        "opening_balance": Decimal("500.00"),
        "notes": "Test customer",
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


def test_create_customer_sets_defaults_and_normalises(customer_payload):
    payload = dict(customer_payload)
    payload.pop("opening_balance", None)
    customer = Customer.objects.create(**payload)
    assert customer.pk is not None
    assert customer.name == "Rao Paints"
    assert customer.phone == "9876543210"
    assert customer.alt_phone == "9876543211"
    assert customer.gstin == "27AAPFU0939R1ZB"
    assert customer.state_code == "MH"
    assert customer.opening_balance == Decimal("0.00")


def test_opening_balance_defaults_to_zero():
    customer = Customer.objects.create(name="Plain", phone="9876543210")
    assert customer.opening_balance == Decimal("0.00")


def test_create_customer_with_opening_balance(customer_payload):
    customer = Customer.objects.create(**customer_payload)
    assert customer.opening_balance == Decimal("500.00")


def test_service_create_update_deactivate_activate(customer_payload):
    customer = Customer.objects.create(
        name="Rao Paints", phone="9876543210", notes="original", is_active=True
    )
    serializer = _FakeSerializer(customer)
    created = CustomerService.create_customer(serializer, _FakeRequest())
    assert created.pk == customer.pk
    assert created.is_active

    update_serializer = type(
        "S", (), {"validated_data": {"phone": "9876543212", "notes": "updated"}}
    )()
    updated = CustomerService.update_customer(customer, update_serializer, _FakeRequest())
    customer.refresh_from_db()
    assert customer.phone == "9876543212"
    assert customer.notes == "updated"
    assert updated.pk == customer.pk

    deactivated = CustomerService.deactivate_customer(customer, _FakeRequest())
    assert not deactivated.is_active
    customer.refresh_from_db()
    assert not customer.is_active

    # Repeat deactivate is a no-op
    CustomerService.deactivate_customer(customer, _FakeRequest())
    customer.refresh_from_db()
    assert not customer.is_active

    activated = CustomerService.activate_customer(customer, _FakeRequest())
    assert activated.is_active
    customer.refresh_from_db()
    assert customer.is_active


def test_opening_balance_negative_hits_database_constraint(customer_payload):
    payload = dict(customer_payload)
    payload["opening_balance"] = Decimal("-10.00")
    with pytest.raises(IntegrityError):
        Customer.objects.create(**payload)


def test_search_fields_indexed():
    Customer.objects.create(name="Alpha", phone="9876543210")
    Customer.objects.create(name="Beta", phone="9876543211")
    qs = Customer.objects.filter(phone__icontains="987654321")
    assert qs.count() == 2


def test_instance_delete_raises_validation_error():
    customer = Customer.objects.create(name="Alpha", phone="9876543210")
    with pytest.raises(ValidationError):
        customer.delete()
    assert Customer.objects.filter(pk=customer.pk).exists()


def test_queryset_delete_raises_validation_error():
    Customer.objects.create(name="Alpha", phone="9876543210")
    with pytest.raises(ValidationError):
        Customer.objects.all().delete()
    assert Customer.objects.count() == 1
