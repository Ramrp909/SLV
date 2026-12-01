"""Views for the stock app: POST /api/v1/stock/opening/."""

from common.errors import METHOD_NOT_ALLOWED
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import IDEMPOTENCY_KEY_PARAMETER, idempotent
from apps.stock.api_errors import serializer_error_response, stock_error_response
from apps.stock.exceptions import StockError
from apps.stock.operations import record_opening_stock
from apps.stock.serializers import (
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
