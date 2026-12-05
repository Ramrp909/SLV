"""Views for parties app: Customer and Broker."""

from common.errors import METHOD_NOT_ALLOWED, NOT_FOUND, VALIDATION_ERROR
from common.pagination import StandardPagination
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.parties.models import Broker, Customer
from apps.parties.selectors import (
    apply_broker_filters,
    apply_customer_filters,
    broker_queryset,
    customer_queryset,
)
from apps.parties.serializers import BrokerSerializer, CustomerSerializer
from apps.parties.services import BrokerService, CustomerService


def _customer_not_found():
    return Response(
        {"code": NOT_FOUND, "message": "Customer not found", "fields": {}},
        status=status.HTTP_404_NOT_FOUND,
    )


def _method_not_allowed(message):
    return Response(
        {"code": METHOD_NOT_ALLOWED, "message": message, "fields": {}},
        status=status.HTTP_405_METHOD_NOT_ALLOWED,
    )


def _validation_response(errors):
    fields = {}
    for field, errors_list in errors.items():
        first = errors_list[0] if isinstance(errors_list, list) else errors_list
        fields[field] = first if isinstance(first, str) else str(first)
    return Response(
        {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
        status=status.HTTP_400_BAD_REQUEST,
    )


# ---------------------------------------------------------------------------
# Customer list / create
# ---------------------------------------------------------------------------


class CustomerListCreateView(APIView):
    """GET and POST /api/v1/customers/."""

    permission_classes = [IsAuthenticated]
    serializer_class = CustomerSerializer
    pagination_class = StandardPagination

    @extend_schema(
        operation_id="customersList",
        tags=["parties"],
        summary="List customers",
        description="Paginated list of customers. Filter: is_active. Search: name or phone.",
        parameters=[
            OpenApiParameter(name="is_active", type=bool, description="Filter by active flag"),
            OpenApiParameter(name="search", type=str, description="Search in name or phone"),
            OpenApiParameter(
                name="ordering",
                type=str,
                description="name, phone, created_at (prefix with '-' for descending)",
            ),
            OpenApiParameter(name="page", type=int, description="Page number"),
            OpenApiParameter(name="page_size", type=int, description="Page size (max 100)"),
        ],
        responses={
            200: OpenApiResponse(
                response=CustomerSerializer(many=True),
                description="Paginated list of customers",
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def get(self, request):
        queryset, error = apply_customer_filters(customer_queryset(), request)
        if error:
            return error
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = CustomerSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id="customersCreate",
        tags=["parties"],
        summary="Create customer",
        description="Create a new customer. Phone is required and must be 10 digits.",
        request=CustomerSerializer,
        responses={
            201: CustomerSerializer,
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def post(self, request):
        serializer = CustomerSerializer(data=request.data, context={"request": request})
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = CustomerService.create_customer(serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Customer already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            CustomerSerializer(instance, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Customer detail
# ---------------------------------------------------------------------------


class CustomerDetailView(APIView):
    """GET, PUT, PATCH /api/v1/customers/{id}/. DELETE returns 405."""

    permission_classes = [IsAuthenticated]
    serializer_class = CustomerSerializer

    def _get_customer(self, pk):
        try:
            return Customer.objects.get(pk=pk)
        except Customer.DoesNotExist:
            return None

    @extend_schema(
        operation_id="customersRetrieve",
        tags=["parties"],
        summary="Get customer",
        responses={
            200: OpenApiResponse(response=CustomerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
        },
    )
    def get(self, request, pk):
        customer = self._get_customer(pk)
        if customer is None:
            return _customer_not_found()
        return Response(CustomerSerializer(customer, context={"request": request}).data)

    @extend_schema(
        operation_id="customersUpdate",
        tags=["parties"],
        summary="Update customer (full)",
        request=CustomerSerializer,
        responses={
            200: OpenApiResponse(response=CustomerSerializer),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
        },
    )
    def put(self, request, pk):
        customer = self._get_customer(pk)
        if customer is None:
            return _customer_not_found()
        serializer = CustomerSerializer(customer, data=request.data, context={"request": request})
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = CustomerService.update_customer(customer, serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Customer already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(CustomerSerializer(instance, context={"request": request}).data)

    @extend_schema(
        operation_id="customersPartialUpdate",
        tags=["parties"],
        summary="Update customer (partial)",
        request=CustomerSerializer,
        responses={
            200: OpenApiResponse(response=CustomerSerializer),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
        },
    )
    def patch(self, request, pk):
        customer = self._get_customer(pk)
        if customer is None:
            return _customer_not_found()
        serializer = CustomerSerializer(
            customer, data=request.data, partial=True, context={"request": request}
        )
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = CustomerService.update_customer(customer, serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Customer already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(CustomerSerializer(instance, context={"request": request}).data)

    @extend_schema(
        operation_id="customersDestroy",
        tags=["parties"],
        summary="Delete customer (not allowed)",
        description="Customers are deactivated, never deleted. Use /deactivate/ instead.",
        responses={
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
            405: OpenApiResponse(description="Method not allowed"),
        },
    )
    def delete(self, request, pk):
        return _method_not_allowed("DELETE not allowed; deactivate instead of delete")


# ---------------------------------------------------------------------------
# Customer activate / deactivate
# ---------------------------------------------------------------------------


class CustomerDeactivateView(APIView):
    """POST /api/v1/customers/{id}/deactivate/"""

    permission_classes = [IsAuthenticated]
    serializer_class = CustomerSerializer

    @extend_schema(
        operation_id="customersDeactivate",
        tags=["parties"],
        summary="Deactivate customer",
        responses={
            200: OpenApiResponse(response=CustomerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
        },
    )
    def post(self, request, pk):
        try:
            customer = Customer.objects.get(pk=pk)
        except Customer.DoesNotExist:
            return _customer_not_found()
        instance = CustomerService.deactivate_customer(customer, request)
        return Response(CustomerSerializer(instance, context={"request": request}).data)


class CustomerActivateView(APIView):
    """POST /api/v1/customers/{id}/activate/"""

    permission_classes = [IsAuthenticated]
    serializer_class = CustomerSerializer

    @extend_schema(
        operation_id="customersActivate",
        tags=["parties"],
        summary="Activate customer",
        responses={
            200: OpenApiResponse(response=CustomerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Customer not found"),
        },
    )
    def post(self, request, pk):
        try:
            customer = Customer.objects.get(pk=pk)
        except Customer.DoesNotExist:
            return _customer_not_found()
        instance = CustomerService.activate_customer(customer, request)
        return Response(CustomerSerializer(instance, context={"request": request}).data)


def _broker_not_found():
    return Response(
        {"code": NOT_FOUND, "message": "Broker not found", "fields": {}},
        status=status.HTTP_404_NOT_FOUND,
    )


# ---------------------------------------------------------------------------
# Broker list / create
# ---------------------------------------------------------------------------


class BrokerListCreateView(APIView):
    """GET and POST /api/v1/brokers/."""

    permission_classes = [IsAuthenticated]
    serializer_class = BrokerSerializer
    pagination_class = StandardPagination

    @extend_schema(
        operation_id="brokersList",
        tags=["parties"],
        summary="List brokers",
        description="Paginated list of brokers. Filter: is_active. Search: name or phone.",
        parameters=[
            OpenApiParameter(name="is_active", type=bool, description="Filter by active flag"),
            OpenApiParameter(name="search", type=str, description="Search in name or phone"),
            OpenApiParameter(
                name="ordering",
                type=str,
                description="name, phone, created_at (prefix with '-' for descending)",
            ),
            OpenApiParameter(name="page", type=int, description="Page number"),
            OpenApiParameter(name="page_size", type=int, description="Page size (max 100)"),
        ],
        responses={
            200: OpenApiResponse(
                response=BrokerSerializer(many=True),
                description="Paginated list of brokers",
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def get(self, request):
        queryset, error = apply_broker_filters(broker_queryset(), request)
        if error:
            return error
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = BrokerSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id="brokersCreate",
        tags=["parties"],
        summary="Create broker",
        description="Create a new broker. Phone is required and must be 10 digits.",
        request=BrokerSerializer,
        responses={
            201: BrokerSerializer,
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def post(self, request):
        serializer = BrokerSerializer(data=request.data, context={"request": request})
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = BrokerService.create_broker(serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Broker already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            BrokerSerializer(instance, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Broker detail
# ---------------------------------------------------------------------------


class BrokerDetailView(APIView):
    """GET, PUT, PATCH /api/v1/brokers/{id}/. DELETE returns 405."""

    permission_classes = [IsAuthenticated]
    serializer_class = BrokerSerializer

    def _get_broker(self, pk):
        try:
            return Broker.objects.get(pk=pk)
        except Broker.DoesNotExist:
            return None

    @extend_schema(
        operation_id="brokersRetrieve",
        tags=["parties"],
        summary="Get broker",
        responses={
            200: OpenApiResponse(response=BrokerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
        },
    )
    def get(self, request, pk):
        broker = self._get_broker(pk)
        if broker is None:
            return _broker_not_found()
        return Response(BrokerSerializer(broker, context={"request": request}).data)

    @extend_schema(
        operation_id="brokersUpdate",
        tags=["parties"],
        summary="Update broker (full)",
        request=BrokerSerializer,
        responses={
            200: OpenApiResponse(response=BrokerSerializer),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
        },
    )
    def put(self, request, pk):
        broker = self._get_broker(pk)
        if broker is None:
            return _broker_not_found()
        serializer = BrokerSerializer(broker, data=request.data, context={"request": request})
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = BrokerService.update_broker(broker, serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Broker already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(BrokerSerializer(instance, context={"request": request}).data)

    @extend_schema(
        operation_id="brokersPartialUpdate",
        tags=["parties"],
        summary="Update broker (partial)",
        request=BrokerSerializer,
        responses={
            200: OpenApiResponse(response=BrokerSerializer),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
        },
    )
    def patch(self, request, pk):
        broker = self._get_broker(pk)
        if broker is None:
            return _broker_not_found()
        serializer = BrokerSerializer(
            broker, data=request.data, partial=True, context={"request": request}
        )
        if not serializer.is_valid():
            return _validation_response(serializer.errors)
        try:
            with transaction.atomic():
                instance = BrokerService.update_broker(broker, serializer, request)
        except IntegrityError:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Broker already exists.",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            fields = {}
            if hasattr(exc, "message_dict") and exc.message_dict:
                for field, errors in exc.message_dict.items():
                    fields[field] = errors[0] if isinstance(errors, list) else str(errors)
            return Response(
                {"code": VALIDATION_ERROR, "message": "Validation failed", "fields": fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(BrokerSerializer(instance, context={"request": request}).data)

    @extend_schema(
        operation_id="brokersDestroy",
        tags=["parties"],
        summary="Delete broker (not allowed)",
        description="Brokers are deactivated, never deleted. Use /deactivate/ instead.",
        responses={
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
            405: OpenApiResponse(description="Method not allowed"),
        },
    )
    def delete(self, request, pk):
        return _method_not_allowed("DELETE not allowed; deactivate instead of delete")


# ---------------------------------------------------------------------------
# Broker activate / deactivate
# ---------------------------------------------------------------------------


class BrokerDeactivateView(APIView):
    """POST /api/v1/brokers/{id}/deactivate/"""

    permission_classes = [IsAuthenticated]
    serializer_class = BrokerSerializer

    @extend_schema(
        operation_id="brokersDeactivate",
        tags=["parties"],
        summary="Deactivate broker",
        responses={
            200: OpenApiResponse(response=BrokerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
        },
    )
    def post(self, request, pk):
        try:
            broker = Broker.objects.get(pk=pk)
        except Broker.DoesNotExist:
            return _broker_not_found()
        instance = BrokerService.deactivate_broker(broker, request)
        return Response(BrokerSerializer(instance, context={"request": request}).data)


class BrokerActivateView(APIView):
    """POST /api/v1/brokers/{id}/activate/"""

    permission_classes = [IsAuthenticated]
    serializer_class = BrokerSerializer

    @extend_schema(
        operation_id="brokersActivate",
        tags=["parties"],
        summary="Activate broker",
        responses={
            200: OpenApiResponse(response=BrokerSerializer),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Broker not found"),
        },
    )
    def post(self, request, pk):
        try:
            broker = Broker.objects.get(pk=pk)
        except Broker.DoesNotExist:
            return _broker_not_found()
        instance = BrokerService.activate_broker(broker, request)
        return Response(BrokerSerializer(instance, context={"request": request}).data)
