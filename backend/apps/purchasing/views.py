"""Views for the purchasing app: GET/POST /api/v1/purchases/, GET /api/v1/purchases/{id}/."""

from common.errors import METHOD_NOT_ALLOWED, NOT_FOUND, VALIDATION_ERROR
from common.pagination import StandardPagination
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import IDEMPOTENCY_KEY_PARAMETER, idempotent
from apps.purchasing.api_errors import (
    purchase_error_response,
    serializer_error_response,
    stock_error_response,
)
from apps.purchasing.models import Purchase, PurchaseReturn
from apps.purchasing.serializers import (
    PurchaseCreateSerializer,
    PurchaseReturnCreateSerializer,
    PurchaseReturnSerializer,
    PurchaseSerializer,
)
from apps.purchasing.services import (
    PurchaseError,
    PurchaseReturnError,
    PurchaseReturnService,
    PurchaseService,
)
from apps.stock.exceptions import StockError


def _method_not_allowed(message: str) -> Response:
    return Response(
        {"code": METHOD_NOT_ALLOWED, "message": message, "fields": {}},
        status=status.HTTP_405_METHOD_NOT_ALLOWED,
    )


def _purchase_not_found() -> Response:
    return Response(
        {"code": NOT_FOUND, "message": "Purchase not found", "fields": {}},
        status=status.HTTP_404_NOT_FOUND,
    )


class PurchaseListCreateView(APIView):
    """GET and POST /api/v1/purchases/."""

    permission_classes = [IsAuthenticated]
    serializer_class = PurchaseSerializer
    pagination_class = StandardPagination

    @extend_schema(
        operation_id="purchasesList",
        tags=["purchasing"],
        summary="List purchases",
        description="Paginated list of purchases. Filter by company.",
        parameters=[
            OpenApiParameter(name="company", type=int, description="Filter by company id"),
            OpenApiParameter(
                name="ordering", type=str, description="Ordering field (prefix '-' for descending)"
            ),
            OpenApiParameter(name="page", type=int, description="Page number"),
            OpenApiParameter(name="page_size", type=int, description="Page size (max 100)"),
        ],
        responses={
            200: OpenApiResponse(
                response=PurchaseSerializer(many=True), description="Paginated list of purchases"
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def get(self, request):
        queryset = (
            Purchase.objects.select_related("company").prefetch_related("items__product").all()
        )
        company = request.query_params.get("company")
        if company is not None:
            try:
                queryset = queryset.filter(company_id=int(company.strip()))
            except (ValueError, AttributeError):
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": "Invalid company filter",
                        "fields": {"company": "Must be an integer"},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        ordering = request.query_params.get("ordering", "-purchase_date,-id")
        allowed = {
            "id",
            "-id",
            "purchase_date",
            "-purchase_date",
            "grand_total",
            "-grand_total",
            "created_at",
            "-created_at",
        }
        fields = [part.strip() for part in ordering.split(",") if part.strip()]
        if not fields:
            fields = ["-purchase_date", "-id"]
        for field in fields:
            if field not in allowed:
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": f"Invalid ordering field: {field}",
                        "fields": {"ordering": f"Allowed fields: {', '.join(sorted(allowed))}"},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        queryset = queryset.order_by(*fields)
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = PurchaseSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id="purchasesCreate",
        tags=["purchasing"],
        summary="Create a purchase",
        description="Create a purchase entry (stock in). Requires Idempotency-Key header.",
        request=PurchaseCreateSerializer,
        responses={
            201: OpenApiResponse(response=PurchaseSerializer, description="Purchase created"),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            409: OpenApiResponse(description="Conflict - idempotency key reused or stock rule"),
        },
        parameters=[IDEMPOTENCY_KEY_PARAMETER],
    )
    @idempotent
    def post(self, request):
        serializer = PurchaseCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)
        try:
            purchase = PurchaseService.create_purchase(
                company=serializer.validated_data["company"],
                supplier_invoice_no=serializer.validated_data["supplier_invoice_no"],
                supplier_state=serializer.validated_data["supplier_state"],
                purchase_date=serializer.validated_data["purchase_date"],
                notes=serializer.validated_data["notes"],
                items=serializer.validated_data["items"],
                request=request,
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        except PurchaseError as exc:
            http_status, body = purchase_error_response(exc)
            return Response(body, status=http_status)
        except StockError as exc:
            http_status, body = stock_error_response(exc)
            return Response(body, status=http_status)
        return Response(PurchaseSerializer(purchase).data, status=status.HTTP_201_CREATED)

    def put(self, request):
        return _method_not_allowed("PUT not allowed; purchases are append-only")

    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; purchases are append-only")

    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; purchases are append-only")


class PurchaseDetailView(APIView):
    """GET /api/v1/purchases/{id}/ - single purchase detail."""

    permission_classes = [IsAuthenticated]
    serializer_class = PurchaseSerializer

    @extend_schema(
        operation_id="purchasesRetrieve",
        tags=["purchasing"],
        summary="Get a purchase",
        responses={
            200: OpenApiResponse(response=PurchaseSerializer, description="Purchase detail"),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Purchase not found"),
        },
    )
    def get(self, request, pk):
        try:
            purchase = (
                Purchase.objects.select_related("company")
                .prefetch_related("items__product")
                .get(pk=pk)
            )
        except Purchase.DoesNotExist:
            return _purchase_not_found()
        return Response(PurchaseSerializer(purchase).data)

    @extend_schema(exclude=True)
    def post(self, request, pk):
        return _method_not_allowed("POST not allowed; use GET to read a purchase")

    @extend_schema(exclude=True)
    def put(self, request, pk):
        return _method_not_allowed("PUT not allowed; purchases are append-only")

    @extend_schema(exclude=True)
    def patch(self, request, pk):
        return _method_not_allowed("PATCH not allowed; purchases are append-only")

    @extend_schema(exclude=True)
    def delete(self, request, pk):
        return _method_not_allowed("DELETE not allowed; purchases are append-only")


def _purchase_return_not_found() -> Response:
    return Response(
        {"code": NOT_FOUND, "message": "Purchase return not found", "fields": {}},
        status=status.HTTP_404_NOT_FOUND,
    )


class PurchaseReturnListCreateView(APIView):
    """GET and POST /api/v1/purchase-returns/."""

    permission_classes = [IsAuthenticated]
    serializer_class = PurchaseReturnSerializer
    pagination_class = StandardPagination

    @extend_schema(
        operation_id="purchaseReturnsList",
        tags=["purchasing"],
        summary="List purchase returns",
        description="Paginated list of purchase returns. Filter by company.",
        parameters=[
            OpenApiParameter(name="company", type=int, description="Filter by company id"),
            OpenApiParameter(
                name="ordering", type=str, description="Ordering field (prefix '-' for descending)"
            ),
            OpenApiParameter(name="page", type=int, description="Page number"),
            OpenApiParameter(name="page_size", type=int, description="Page size (max 100)"),
        ],
        responses={
            200: OpenApiResponse(
                response=PurchaseReturnSerializer(many=True),
                description="Paginated list of purchase returns",
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def get(self, request):
        queryset = (
            PurchaseReturn.objects.select_related("company")
            .prefetch_related("items__product")
            .all()
        )
        company = request.query_params.get("company")
        if company is not None:
            try:
                queryset = queryset.filter(company_id=int(company.strip()))
            except (ValueError, AttributeError):
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": "Invalid company filter",
                        "fields": {"company": "Must be an integer"},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        ordering = request.query_params.get("ordering", "-return_date,-id")
        allowed = {
            "id",
            "-id",
            "return_date",
            "-return_date",
            "total",
            "-total",
            "created_at",
            "-created_at",
        }
        fields = [part.strip() for part in ordering.split(",") if part.strip()]
        if not fields:
            fields = ["-return_date", "-id"]
        for field in fields:
            if field not in allowed:
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": f"Invalid ordering field: {field}",
                        "fields": {"ordering": f"Allowed fields: {', '.join(sorted(allowed))}"},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        queryset = queryset.order_by(*fields)
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = PurchaseReturnSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id="purchaseReturnsCreate",
        tags=["purchasing"],
        summary="Create a purchase return",
        description="Return stock to a company with GST reversed. Requires Idempotency-Key header.",
        request=PurchaseReturnCreateSerializer,
        responses={
            201: OpenApiResponse(
                response=PurchaseReturnSerializer, description="Purchase return created"
            ),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
            409: OpenApiResponse(description="Conflict - idempotency key reused or stock rule"),
        },
        parameters=[IDEMPOTENCY_KEY_PARAMETER],
    )
    @idempotent
    def post(self, request):
        serializer = PurchaseReturnCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)
        try:
            purchase_return = PurchaseReturnService.create_purchase_return(
                company=serializer.validated_data["company"],
                return_date=serializer.validated_data["return_date"],
                reason=serializer.validated_data["reason"],
                items=serializer.validated_data["items"],
                request=request,
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        except PurchaseReturnError as exc:
            http_status, body = purchase_error_response(exc)
            return Response(body, status=http_status)
        except StockError as exc:
            http_status, body = stock_error_response(exc)
            return Response(body, status=http_status)
        return Response(
            PurchaseReturnSerializer(purchase_return).data, status=status.HTTP_201_CREATED
        )

    def put(self, request):
        return _method_not_allowed("PUT not allowed; purchase returns are append-only")

    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; purchase returns are append-only")

    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; purchase returns are append-only")


class PurchaseReturnDetailView(APIView):
    """GET /api/v1/purchase-returns/{id}/ - single purchase return detail."""

    permission_classes = [IsAuthenticated]
    serializer_class = PurchaseReturnSerializer

    @extend_schema(
        operation_id="purchaseReturnsRetrieve",
        tags=["purchasing"],
        summary="Get a purchase return",
        responses={
            200: OpenApiResponse(
                response=PurchaseReturnSerializer, description="Purchase return detail"
            ),
            401: OpenApiResponse(description="Unauthenticated"),
            404: OpenApiResponse(description="Purchase return not found"),
        },
    )
    def get(self, request, pk):
        try:
            purchase_return = (
                PurchaseReturn.objects.select_related("company")
                .prefetch_related("items__product")
                .get(pk=pk)
            )
        except PurchaseReturn.DoesNotExist:
            return _purchase_return_not_found()
        return Response(PurchaseReturnSerializer(purchase_return).data)

    @extend_schema(exclude=True)
    def post(self, request, pk):
        return _method_not_allowed("POST not allowed; use GET to read a purchase return")

    @extend_schema(exclude=True)
    def put(self, request, pk):
        return _method_not_allowed("PUT not allowed; purchase returns are append-only")

    @extend_schema(exclude=True)
    def patch(self, request, pk):
        return _method_not_allowed("PATCH not allowed; purchase returns are append-only")

    @extend_schema(exclude=True)
    def delete(self, request, pk):
        return _method_not_allowed("DELETE not allowed; purchase returns are append-only")
