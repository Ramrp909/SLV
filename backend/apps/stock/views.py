"""Views for the stock app: POST /api/v1/stock/opening/, POST /api/v1/stock/adjustments/, GET /api/v1/stock/movements/."""

from datetime import date

from common.errors import METHOD_NOT_ALLOWED, NOT_FOUND, VALIDATION_ERROR
from common.pagination import StandardPagination
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import IDEMPOTENCY_KEY_PARAMETER, idempotent
from apps.stock.api_errors import serializer_error_response, stock_error_response
from apps.stock.exceptions import StockError
from apps.stock.models import MovementType, StockMovement
from apps.stock.operations import record_adjustment, record_opening_stock
from apps.stock.serializers import (
    AdjustmentRequestSerializer,
    MovementSerializer,
    OpeningRequestSerializer,
    ProductStockSnapshotSerializer,
)


def _method_not_allowed(message: str) -> Response:
    return Response(
        {"code": METHOD_NOT_ALLOWED, "message": message, "fields": {}},
        status=status.HTTP_405_METHOD_NOT_ALLOWED,
    )


@extend_schema(
    tags=["stock"],
    summary="Record opening stock",
    description="Record the opening stock for a product that has no stock history.",
)
class OpeningView(APIView):
    """POST /api/v1/stock/opening/ - record opening stock (idempotent)."""

    permission_classes = [IsAuthenticated]
    serializer_class = OpeningRequestSerializer

    @extend_schema(
        request=OpeningRequestSerializer,
        responses={
            201: OpenApiResponse(description="Opening stock recorded"),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            409: OpenApiResponse(
                description="Conflict - opening not allowed or idempotency key reused"
            ),
        },
        parameters=[IDEMPOTENCY_KEY_PARAMETER],
    )
    @idempotent
    def post(self, request):
        serializer = OpeningRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)
        try:
            movement, product_snapshot = record_opening_stock(
                product_id=serializer.validated_data["product"],
                quantity=serializer.validated_data["quantity"],
                unit_cost=serializer.validated_data["unit_cost"],
                movement_date=serializer.validated_data["movement_date"],
                request=request,
            )
        except StockError as exc:
            http_status, body = stock_error_response(exc)
            return Response(body, status=http_status)
        return Response(
            {
                "movement": MovementSerializer(movement).data,
                "product": ProductStockSnapshotSerializer(product_snapshot).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def get(self, request):
        return _method_not_allowed("GET not allowed; use POST to record opening stock")

    def put(self, request):
        return _method_not_allowed("PUT not allowed; use POST to record opening stock")

    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; use POST to record opening stock")

    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; use POST to record opening stock")


class AdjustmentView(APIView):
    """POST /api/v1/stock/adjustments/ - record a stock adjustment (idempotent)."""

    permission_classes = [IsAuthenticated]
    serializer_class = AdjustmentRequestSerializer

    @extend_schema(
        tags=["stock"],
        summary="Record a stock adjustment",
        description="Record an ADJ_IN or ADJ_OUT stock movement for a product.",
        request=AdjustmentRequestSerializer,
        responses={
            201: OpenApiResponse(description="Adjustment recorded"),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            409: OpenApiResponse(
                description="Conflict - insufficient stock, stock not tracked, or idempotency key reused"
            ),
        },
        parameters=[IDEMPOTENCY_KEY_PARAMETER],
    )
    @idempotent
    def post(self, request):
        serializer = AdjustmentRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)
        try:
            movement, product_snapshot = record_adjustment(
                product_id=serializer.validated_data["product"],
                direction=serializer.validated_data["direction"],
                quantity=serializer.validated_data["quantity"],
                reason_code=serializer.validated_data["reason_code"],
                note=serializer.validated_data.get("note", ""),
                unit_cost=serializer.validated_data.get("unit_cost"),
                movement_date=serializer.validated_data["movement_date"],
                request=request,
            )
        except StockError as exc:
            http_status, body = stock_error_response(exc)
            return Response(body, status=http_status)
        return Response(
            {
                "movement": MovementSerializer(movement).data,
                "product": ProductStockSnapshotSerializer(product_snapshot).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def get(self, request):
        return _method_not_allowed("GET not allowed; use POST to record a stock adjustment")

    def put(self, request):
        return _method_not_allowed("PUT not allowed; use POST to record a stock adjustment")

    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; use POST to record a stock adjustment")

    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; use POST to record a stock adjustment")


_MOVEMENT_ORDERING_FIELDS = {
    "id",
    "movement_date",
    "created_at",
    "quantity",
    "-id",
    "-movement_date",
    "-created_at",
    "-quantity",
}


def _movement_not_found():
    return Response(
        {"code": NOT_FOUND, "message": "Movement not found", "fields": {}},
        status=status.HTTP_404_NOT_FOUND,
    )


def _validate_ordering(value):
    if not value:
        return ["-id"], None
    fields = [part.strip() for part in value.split(",") if part.strip()]
    for field in fields:
        if field not in _MOVEMENT_ORDERING_FIELDS:
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": f"Invalid ordering field: {field}",
                    "fields": {
                        "ordering": "Allowed fields: id, movement_date, created_at, quantity (prefix '-' for descending)"
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
    return fields, None


def _parse_iso_date(value, field_name):
    if value is None:
        return None, None
    try:
        parsed = date.fromisoformat(value.strip())
    except (ValueError, AttributeError):
        return None, Response(
            {
                "code": VALIDATION_ERROR,
                "message": f"Invalid date for {field_name}",
                "fields": {field_name: f"Must be an ISO date (YYYY-MM-DD): {value}"},
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return parsed, None


class MovementListView(APIView):
    """GET /api/v1/stock/movements/ - paginated, filterable movement history."""

    permission_classes = [IsAuthenticated]
    serializer_class = MovementSerializer
    pagination_class = StandardPagination

    @extend_schema(
        operation_id="stockMovementsList",
        tags=["stock"],
        summary="List stock movements",
        description="Paginated list of stock movements. Filters: product, product_code, company, movement_type, direction, reference_type, reference_id, date_from, date_to. Ordering: id, movement_date, created_at, quantity.",
        parameters=[
            OpenApiParameter(name="product", type=int, description="Filter by product id"),
            OpenApiParameter(
                name="product_code",
                type=str,
                description="Filter by product code (case-insensitive exact)",
            ),
            OpenApiParameter(name="company", type=int, description="Filter by company id"),
            OpenApiParameter(name="movement_type", type=str, description="Filter by movement type"),
            OpenApiParameter(
                name="direction", type=str, description="Filter by direction: in or out"
            ),
            OpenApiParameter(
                name="reference_type", type=str, description="Filter by reference type"
            ),
            OpenApiParameter(name="reference_id", type=str, description="Filter by reference id"),
            OpenApiParameter(
                name="date_from",
                type=str,
                description="Filter movement_date on or after (ISO date)",
            ),
            OpenApiParameter(
                name="date_to", type=str, description="Filter movement_date on or before (ISO date)"
            ),
            OpenApiParameter(
                name="ordering", type=str, description="Ordering field (prefix '-' for descending)"
            ),
            OpenApiParameter(name="page", type=int, description="Page number"),
            OpenApiParameter(name="page_size", type=int, description="Page size (max 100)"),
        ],
        responses={
            200: OpenApiResponse(
                response=MovementSerializer(many=True), description="Paginated list of movements"
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def get(self, request):
        queryset = StockMovement.objects.select_related("product", "product__company").all()

        product, error = self._int_filter(
            request.query_params.get("product"), "product", queryset, "product_id"
        )
        if error:
            return error
        if product is not None:
            queryset = queryset.filter(product_id=product)

        product_code = request.query_params.get("product_code")
        if product_code is not None:
            product_code = product_code.strip()
            if product_code:
                queryset = queryset.filter(product__product_code__iexact=product_code)

        company, error = self._int_filter(
            request.query_params.get("company"), "company", queryset, "product__company_id"
        )
        if error:
            return error
        if company is not None:
            queryset = queryset.filter(product__company_id=company)

        movement_type = request.query_params.get("movement_type")
        if movement_type is not None:
            movement_type = movement_type.strip()
            if movement_type not in {c.value for c in MovementType}:
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": f"Invalid movement type: {movement_type}",
                        "fields": {
                            "movement_type": f"Allowed values: {', '.join(c.value for c in MovementType)}"
                        },
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(movement_type=movement_type)

        direction = request.query_params.get("direction")
        if direction is not None:
            direction = direction.strip().lower()
            if direction not in ("in", "out"):
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": f"Invalid direction: {direction}",
                        "fields": {"direction": "Allowed values: in, out"},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if direction == "in":
                queryset = queryset.filter(quantity__gt=0)
            else:
                queryset = queryset.filter(quantity__lt=0)

        reference_type = request.query_params.get("reference_type")
        if reference_type is not None:
            reference_type = reference_type.strip()
            if reference_type:
                queryset = queryset.filter(reference_type=reference_type)

        reference_id = request.query_params.get("reference_id")
        if reference_id is not None:
            reference_id = reference_id.strip()
            if reference_id:
                queryset = queryset.filter(reference_id=reference_id)

        date_from, error = _parse_iso_date(request.query_params.get("date_from"), "date_from")
        if error:
            return error
        date_to, error = _parse_iso_date(request.query_params.get("date_to"), "date_to")
        if error:
            return error
        if date_from is not None:
            queryset = queryset.filter(movement_date__gte=date_from)
        if date_to is not None:
            queryset = queryset.filter(movement_date__lte=date_to)
        if date_from is not None and date_to is not None and date_from > date_to:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "date_from must not be after date_to",
                    "fields": {"date_from": "date_from must not be after date_to"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        ordering_fields, error = _validate_ordering(request.query_params.get("ordering"))
        if error:
            return error
        queryset = queryset.order_by(*ordering_fields)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = MovementSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def _int_filter(self, value, field_name, queryset, filter_field):
        if value is None:
            return None, None
        try:
            return int(value.strip()), None
        except (ValueError, AttributeError):
            return None, Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": f"Invalid {field_name}: {value}",
                    "fields": {field_name: f"Must be an integer: {value}"},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

    @extend_schema(exclude=True)
    def post(self, request):
        return _method_not_allowed("POST not allowed; use GET to list stock movements")

    @extend_schema(exclude=True)
    def put(self, request):
        return _method_not_allowed("PUT not allowed; use GET to list stock movements")

    @extend_schema(exclude=True)
    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; use GET to list stock movements")

    @extend_schema(exclude=True)
    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; use GET to list stock movements")


class MovementDetailView(APIView):
    """GET /api/v1/stock/movements/{id}/ - single movement detail."""

    permission_classes = [IsAuthenticated]
    serializer_class = MovementSerializer

    @extend_schema(
        operation_id="stockMovementsRetrieve",
        tags=["stock"],
        summary="Get a stock movement",
        responses={
            200: OpenApiResponse(response=MovementSerializer, description="Movement detail"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Movement not found"),
        },
    )
    def get(self, request, pk):
        try:
            movement = StockMovement.objects.select_related("product", "product__company").get(
                pk=pk
            )
        except StockMovement.DoesNotExist:
            return _movement_not_found()
        return Response(MovementSerializer(movement).data)

    @extend_schema(exclude=True)
    def post(self, request, pk):
        return _method_not_allowed("POST not allowed; use GET to read a stock movement")

    @extend_schema(exclude=True)
    def put(self, request, pk):
        return _method_not_allowed("PUT not allowed; use GET to read a stock movement")

    @extend_schema(exclude=True)
    def patch(self, request, pk):
        return _method_not_allowed("PATCH not allowed; use GET to read a stock movement")

    @extend_schema(exclude=True)
    def delete(self, request, pk):
        return _method_not_allowed("DELETE not allowed; use GET to read a stock movement")
