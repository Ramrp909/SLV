"""Read-only query helpers for the parties app."""

from django.db.models import Q

from apps.parties.models import Broker, Customer


def customer_queryset():
    """Base queryset for customers, ordered by name."""
    return Customer.objects.all().order_by("name")


def apply_customer_filters(queryset, request):
    """Apply is_active filter and name/phone search to a customer queryset.

    Returns (queryset, None) or (None, error Response).
    """
    from common.errors import VALIDATION_ERROR
    from rest_framework import status
    from rest_framework.response import Response

    is_active = request.query_params.get("is_active")
    if is_active is not None:
        if is_active.lower() in ("true", "1"):
            queryset = queryset.filter(is_active=True)
        elif is_active.lower() in ("false", "0"):
            queryset = queryset.filter(is_active=False)
        else:
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "is_active must be true or false.",
                    "fields": {"is_active": f"Invalid value: {is_active}"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

    search = request.query_params.get("search")
    if search:
        for term in search.split():
            queryset = queryset.filter(
                Q(name__icontains=term) | Q(phone__icontains=term) | Q(alt_phone__icontains=term)
            )

    ordering = request.query_params.get("ordering", "name")
    fields = [part.strip() for part in str(ordering).split(",") if part.strip()]
    if not fields:
        fields = ["name"]
    allowed = {"name", "phone", "created_at", "-name", "-phone", "-created_at"}
    for field in fields:
        if field.lstrip("-") not in {"name", "phone", "created_at"}:
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": f"Invalid ordering field: {field}",
                    "fields": {"ordering": f"Allowed fields: {', '.join(sorted(allowed))}"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
    queryset = queryset.order_by(*fields)
    return queryset, None


def get_customer(pk):
    """Return the Customer with the given pk, or None."""
    try:
        return Customer.objects.get(pk=pk)
    except Customer.DoesNotExist:
        return None


def broker_queryset():
    """Base queryset for brokers, ordered by name."""
    return Broker.objects.all().order_by("name")


def apply_broker_filters(queryset, request):
    """Apply is_active filter and name/phone search to a broker queryset.

    Returns (queryset, None) or (None, error Response).
    """
    from common.errors import VALIDATION_ERROR
    from rest_framework import status
    from rest_framework.response import Response

    is_active = request.query_params.get("is_active")
    if is_active is not None:
        if is_active.lower() in ("true", "1"):
            queryset = queryset.filter(is_active=True)
        elif is_active.lower() in ("false", "0"):
            queryset = queryset.filter(is_active=False)
        else:
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "is_active must be true or false.",
                    "fields": {"is_active": f"Invalid value: {is_active}"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

    search = request.query_params.get("search")
    if search:
        for term in search.split():
            queryset = queryset.filter(Q(name__icontains=term) | Q(phone__icontains=term))

    ordering = request.query_params.get("ordering", "name")
    fields = [part.strip() for part in str(ordering).split(",") if part.strip()]
    if not fields:
        fields = ["name"]
    allowed = {"name", "phone", "created_at", "-name", "-phone", "-created_at"}
    for field in fields:
        if field.lstrip("-") not in {"name", "phone", "created_at"}:
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": f"Invalid ordering field: {field}",
                    "fields": {"ordering": f"Allowed fields: {', '.join(sorted(allowed))}"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
    queryset = queryset.order_by(*fields)
    return queryset, None


def get_broker(pk):
    """Return the Broker with the given pk, or None."""
    try:
        return Broker.objects.get(pk=pk)
    except Broker.DoesNotExist:
        return None
