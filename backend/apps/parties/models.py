"""Models for parties app: Customer and Broker."""

from decimal import Decimal

from common.validators import normalize_gstin, normalize_phone
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


def _normalise_name(value: str) -> str:
    """Trim and collapse repeated spaces in a customer name."""
    return " ".join(str(value).split())


class CustomerQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError("Customers are deactivated, never deleted.")


class CustomerManager(models.Manager.from_queryset(CustomerQuerySet)):
    pass


class Customer(models.Model):
    """
    A customer of the paint shop (blueprint sections 6.8 and 7.3).

    Customers are deactivated, never deleted. A customer with issued
    invoices cannot be deleted (enforced once invoices exist in phase 8;
    for now there is no delete endpoint).
    """

    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20, db_index=True)
    alt_phone = models.CharField(max_length=20, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    city = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    state_code = models.CharField(max_length=2, blank=True, null=True)
    gstin = models.CharField(max_length=15, blank=True, null=True)
    opening_balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    notes = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=Q(opening_balance__gte=0),
                name="customer_opening_balance_gte_zero",
            ),
        ]

    objects = CustomerManager()

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        raise ValidationError("Customers are deactivated, never deleted.")

    def clean(self):
        if self.name:
            self.name = _normalise_name(self.name)
        if self.phone:
            self.phone = normalize_phone(self.phone)
        if self.alt_phone:
            self.alt_phone = normalize_phone(self.alt_phone)
        if self.gstin:
            self.gstin = normalize_gstin(self.gstin)
        if self.state_code:
            self.state_code = str(self.state_code).strip().upper()
        if self.city:
            self.city = " ".join(str(self.city).split())
        if self.state:
            self.state = " ".join(str(self.state).split())

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class BrokerQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError("Brokers are deactivated, never deleted.")


class BrokerManager(models.Manager.from_queryset(BrokerQuerySet)):
    pass


class Broker(models.Model):
    """
    A broker of the paint shop (blueprint sections 6.7 and 7.3).

    Brokers are deactivated, never deleted. Inactive brokers cannot be
    selected on new invoices (enforced later in billing, phase 8).
    """

    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20, db_index=True)
    address = models.TextField(blank=True, null=True)
    default_commission_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("10.00")
    )
    joined_on = models.DateField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=Q(default_commission_percent__gte=0) & Q(default_commission_percent__lte=100),
                name="broker_default_commission_percent_0_to_100",
            ),
        ]

    objects = BrokerManager()

    def __str__(self):
        return self.name

    def clean(self):
        if self.name:
            self.name = _normalise_name(self.name)
        if self.phone:
            self.phone = normalize_phone(self.phone)

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Brokers are deactivated, never deleted.")
