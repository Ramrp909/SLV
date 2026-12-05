"""Views for core app."""

import os
import tempfile

from common.errors import METHOD_NOT_ALLOWED, NOT_FOUND, VALIDATION_ERROR
from common.excel import XLSX_CONTENT_TYPE
from common.pagination import StandardPagination
from django.conf import settings
from django.http import FileResponse, JsonResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import IDEMPOTENCY_KEY_PARAMETER, idempotent
from apps.core.import_pipeline import (
    ENTITY_PRODUCTS,
    ImportPipelineError,
    create_import_job,
    parse_import_file,
    validate_product_import_with_db,
)
from apps.core.import_service import ImportCommitError, ImportService
from apps.core.models import AppSettings, AuditLog, GstRate, ImportJob
from apps.core.serializers import (
    AppSettingsSerializer,
    AuditLogSerializer,
    GstRateCreateSerializer,
    GstRateSerializer,
    ImportCommitRequestSerializer,
    ImportCommitResponseSerializer,
    ImportValidateRequestSerializer,
    ImportValidateResponseSerializer,
)
from apps.stock.exceptions import StockError


def _method_not_allowed(message: str) -> Response:
    return Response(
        {"code": METHOD_NOT_ALLOWED, "message": message, "fields": {}},
        status=status.HTTP_405_METHOD_NOT_ALLOWED,
    )


class HealthCheckView(APIView):
    """Health check endpoint - no authentication required."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        tags=["system"],
        summary="Health check",
        description="Returns OK status. No authentication required.",
        responses={
            200: OpenApiResponse(description="Health status"),
        },
        auth=[],
    )
    def get(self, request):
        return Response({"status": "ok"}, status=status.HTTP_200_OK)


def api_404_view(request, exception=None):
    """Return JSON 404 for API routes."""
    if request.path.startswith("/api/"):
        return JsonResponse(
            {
                "code": NOT_FOUND,
                "message": "Not found",
                "fields": {},
            },
            status=404,
        )
    from django.shortcuts import render

    return render(request, "404.html", status=404)


@extend_schema(
    tags=["settings"],
    summary="Get settings",
    description="Get the single row of app settings.",
    responses={
        200: AppSettingsSerializer,
        401: OpenApiResponse(description="Unauthenticated"),
    },
)
class SettingsView(APIView):
    """GET and PUT /api/v1/settings/ - single row settings."""

    permission_classes = [IsAuthenticated]
    serializer_class = AppSettingsSerializer

    def get(self, request):
        settings = AppSettings.get_settings()
        serializer = AppSettingsSerializer(settings)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["settings"],
        summary="Update settings",
        description="Partially update app settings. Only provided fields are updated.",
        request=AppSettingsSerializer,
        responses={
            200: AppSettingsSerializer,
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def put(self, request):
        settings = AppSettings.get_settings()
        serializer = AppSettingsSerializer(settings, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["settings"],
    summary="List GST rates",
    description="List all approved GST rates.",
    responses={
        200: OpenApiResponse(description="Paginated list of GST rates"),
        401: OpenApiResponse(description="Unauthenticated"),
    },
)
class GstRateListView(APIView):
    """GET and POST /api/v1/settings/gst-rates/."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        rates = GstRate.objects.all().order_by("rate")
        serializer = GstRateSerializer(rates, many=True)
        return Response({"results": serializer.data}, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["settings"],
        summary="Create GST rate",
        description="Create a new approved GST rate. Rate value is immutable once created.",
        request=GstRateCreateSerializer,
        responses={
            201: GstRateCreateSerializer,
            400: OpenApiResponse(description="Validation error - duplicate rate or invalid value"),
            401: OpenApiResponse(description="Unauthenticated"),
        },
    )
    def post(self, request):
        serializer = GstRateCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


@extend_schema(
    tags=["settings"],
    summary="Update GST rate",
    description="Update label or is_active of a GST rate. Rate value cannot be changed.",
    request=GstRateSerializer,
    responses={
        200: GstRateSerializer,
        400: OpenApiResponse(description="Validation error - rate value cannot be changed"),
        401: OpenApiResponse(description="Unauthenticated"),
        404: OpenApiResponse(description="GST rate not found"),
    },
)
class GstRateDetailView(APIView):
    """PUT /api/v1/settings/gst-rates/{id}/ - update label or is_active only."""

    permission_classes = [IsAuthenticated]
    serializer_class = GstRateSerializer

    def put(self, request, pk):
        try:
            rate = GstRate.objects.get(pk=pk)
        except GstRate.DoesNotExist:
            return Response(
                {
                    "code": NOT_FOUND,
                    "message": "GST rate not found",
                    "fields": {},
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        # Only allow updating label and is_active
        allowed_fields = {"label", "is_active"}
        update_data = {k: v for k, v in request.data.items() if k in allowed_fields}

        if not update_data:
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Only label and is_active can be updated",
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = GstRateSerializer(rate, data=update_data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["system"],
    summary="List audit log entries",
    description="List audit log entries with filtering. Read-only endpoint.",
    parameters=[
        OpenApiParameter(name="action", type=str, description="Filter by action"),
        OpenApiParameter(name="entity_type", type=str, description="Filter by entity type"),
        OpenApiParameter(name="entity_id", type=str, description="Filter by entity ID"),
        OpenApiParameter(
            name="date_from", type=str, description="Filter by date from (YYYY-MM-DD)"
        ),
        OpenApiParameter(name="date_to", type=str, description="Filter by date to (YYYY-MM-DD)"),
        OpenApiParameter(name="search", type=str, description="Search in summary"),
    ],
    responses={
        200: OpenApiResponse(description="Paginated list of audit log entries"),
        401: OpenApiResponse(description="Unauthenticated"),
        405: OpenApiResponse(description="Method not allowed"),
    },
)
class AuditLogView(APIView):
    """GET /api/v1/audit-log/ - read-only audit log."""

    permission_classes = [IsAuthenticated]
    serializer_class = AuditLogSerializer
    pagination_class = StandardPagination

    def get(self, request):
        queryset = AuditLog.objects.all()

        # Filter by action
        action = request.query_params.get("action")
        if action:
            queryset = queryset.filter(action=action)

        # Filter by entity_type
        entity_type = request.query_params.get("entity_type")
        if entity_type:
            queryset = queryset.filter(entity_type=entity_type)

        # Filter by entity_id
        entity_id = request.query_params.get("entity_id")
        if entity_id:
            queryset = queryset.filter(entity_id=entity_id)

        # Filter by date_from
        date_from = request.query_params.get("date_from")
        if date_from:
            queryset = queryset.filter(timestamp__date__gte=date_from)

        # Filter by date_to
        date_to = request.query_params.get("date_to")
        if date_to:
            queryset = queryset.filter(timestamp__date__lte=date_to)

        # Search in summary
        search = request.query_params.get("search")
        if search:
            queryset = queryset.filter(summary__icontains=search)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = AuditLogSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        return Response(
            {"code": METHOD_NOT_ALLOWED, "message": "POST not allowed", "fields": {}},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def put(self, request):
        return Response(
            {"code": METHOD_NOT_ALLOWED, "message": "PUT not allowed", "fields": {}},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def patch(self, request):
        return Response(
            {"code": METHOD_NOT_ALLOWED, "message": "PATCH not allowed", "fields": {}},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def delete(self, request):
        return Response(
            {"code": METHOD_NOT_ALLOWED, "message": "DELETE not allowed", "fields": {}},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


@extend_schema(
    tags=["import"],
    summary="Validate a product Excel import file",
    description="Upload an .xlsx file, run parse and validation, return a preview "
    "(valid rows, errors, warnings) and create an ImportJob with status "
    "VALIDATED or FAILED. Idempotency-Key is not required for validate.",
    request=ImportValidateRequestSerializer,
    responses={
        200: ImportValidateResponseSerializer,
        400: OpenApiResponse(description="Validation error - missing or unreadable file"),
        401: OpenApiResponse(description="Unauthenticated"),
        405: OpenApiResponse(description="Method not allowed"),
    },
)
class ImportProductValidateView(APIView):
    """POST /api/v1/import/products/validate/ - upload and preview a product import.

    POST only: any other method returns a clean 405 METHOD_NOT_ALLOWED.
    Nothing is written to Company/Product/StockMovement; only an ImportJob row
    is recorded.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    http_method_names = ["post"]

    def post(self, request):
        serializer = ImportValidateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["file"]

        fd, temp_path = tempfile.mkstemp(suffix=".xlsx")
        try:
            with os.fdopen(fd, "wb") as temp_fh:
                for chunk in uploaded.chunks():
                    temp_fh.write(chunk)
            try:
                parsed = parse_import_file(temp_path, ENTITY_PRODUCTS)
            except ImportPipelineError as exc:
                return Response(
                    {
                        "code": VALIDATION_ERROR,
                        "message": f"Cannot read Excel file: {exc}",
                        "fields": {},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        finally:
            try:
                os.unlink(temp_path)
            except OSError:
                pass

        total_rows = int(parsed.get("row_count", 0) or 0)
        parsed_rows = parsed.get("rows") or []

        if not parsed.get("header_ok"):
            header_errors = parsed.get("header_errors") or []
            errors = [{"row": 1, "errors": {"file": header_errors}}]
            preview = {
                "new_products": [],
                "updated_products": [],
                "new_companies": [],
                "rows": [],
                "errors": errors,
                "warnings": [],
                "not_billing_ready_count": 0,
                "valid_rows": 0,
                "error_rows": len(errors),
                "status": ImportJob.STATUS_FAILED,
            }
        else:
            preview = validate_product_import_with_db(parsed_rows)

        error_rows = len(preview.get("errors", []))
        status_value = ImportJob.STATUS_FAILED if error_rows else ImportJob.STATUS_VALIDATED
        job = create_import_job(
            entity=ENTITY_PRODUCTS,
            filename=getattr(uploaded, "name", "upload.xlsx") or "upload.xlsx",
            total_rows=total_rows,
            valid_rows=int(preview.get("valid_rows", 0)),
            error_rows=error_rows,
            errors_json=preview.get("errors", []),
            status=status_value,
        )

        return Response(
            {
                "job_id": job.id,
                "status": job.status,
                "total_rows": total_rows,
                "valid_rows": int(preview.get("valid_rows", 0)),
                "error_rows": error_rows,
                "not_billing_ready_count": int(preview.get("not_billing_ready_count", 0)),
                "new_products": preview.get("new_products", []),
                "updated_products": preview.get("updated_products", []),
                "new_companies": sorted(preview.get("new_companies", [])),
                "rows": preview.get("rows", []),
                "errors": preview.get("errors", []),
                "warnings": preview.get("warnings", []),
            },
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["import"],
    summary="Commit a validated product import job",
    description="Commit a validated product import in one transaction: creates new "
    "companies and products, creates opening stock movements through StockService, "
    "updates master data for existing codes, and writes audit entries. Requires "
    "Idempotency-Key header.",
    request=ImportCommitRequestSerializer,
    responses={
        200: OpenApiResponse(
            response=ImportCommitResponseSerializer, description="Import committed"
        ),
        400: OpenApiResponse(description="Validation error"),
        401: OpenApiResponse(description="Unauthenticated"),
        405: OpenApiResponse(description="Method not allowed"),
        409: OpenApiResponse(description="Conflict - idempotency key reused"),
    },
    parameters=[IDEMPOTENCY_KEY_PARAMETER],
)
class ImportProductCommitView(APIView):
    """POST /api/v1/import/products/commit/ - commit a validated product import.

    POST only: any other method returns a clean 405 METHOD_NOT_ALLOWED.
    Everything runs inside a single transaction.atomic(). Idempotency-Key is
    required; the same key with the same payload returns the original result.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ImportCommitRequestSerializer
    http_method_names = ["post"]

    @idempotent
    def post(self, request):
        serializer = ImportCommitRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": "Validation failed",
                    "fields": {
                        field: str(errors[0]) if isinstance(errors, list) else str(errors)
                        for field, errors in serializer.errors.items()
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = ImportService.commit_product_import(
                job_id=serializer.validated_data["job_id"],
                rows=serializer.validated_data["rows"],
                clear_blank_fields=serializer.validated_data["clear_blank_fields"],
                request=request,
                actor=request.user,
            )
        except ImportCommitError as exc:
            return Response(
                {"code": exc.code, "message": exc.message, "fields": exc.fields},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except StockError as exc:
            return Response(
                {"code": exc.code, "message": exc.message, "fields": exc.fields or {}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:  # noqa: BLE001 - stock/DB errors are rolled back by the decorator
            return Response(
                {
                    "code": VALIDATION_ERROR,
                    "message": str(exc),
                    "fields": {},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            ImportCommitResponseSerializer(result).data,
            status=status.HTTP_200_OK,
        )

    def get(self, request):
        return _method_not_allowed("GET not allowed; use POST to commit an import")

    def put(self, request):
        return _method_not_allowed("PUT not allowed; use POST to commit an import")

    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; use POST to commit an import")

    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; use POST to commit an import")


_TEMPLATE_PATH = settings.BASE_DIR.parent / "docs" / "templates" / "product-import-template.xlsx"


@extend_schema(
    tags=["import"],
    summary="Download the blank product import Excel template",
    description="GET /api/v1/import/products/template/ - serves the real template "
    "workbook (docs/templates/product-import-template.xlsx) whose 'Products' "
    "sheet row 1 matches the import template headers exactly.",
    responses={
        200: OpenApiResponse(response=OpenApiTypes.BINARY, description="Excel template file"),
        401: OpenApiResponse(description="Unauthenticated"),
        404: OpenApiResponse(description="Template file not found"),
        405: OpenApiResponse(description="Method not allowed"),
    },
)
class ImportProductTemplateView(APIView):
    """GET /api/v1/import/products/template/ - download the blank product import template."""

    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "put", "patch", "delete"]

    def get(self, request):
        if not _TEMPLATE_PATH.exists():
            return Response(
                {
                    "code": NOT_FOUND,
                    "message": "Import template file not found",
                    "fields": {},
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        response = FileResponse(
            _TEMPLATE_PATH.open("rb"),
            as_attachment=True,
            filename="product-import-template.xlsx",
        )
        response["Content-Type"] = XLSX_CONTENT_TYPE
        return response

    @extend_schema(exclude=True)
    def post(self, request):
        return _method_not_allowed("POST not allowed; use GET to download the template")

    @extend_schema(exclude=True)
    def put(self, request):
        return _method_not_allowed("PUT not allowed; use GET to download the template")

    @extend_schema(exclude=True)
    def patch(self, request):
        return _method_not_allowed("PATCH not allowed; use GET to download the template")

    @extend_schema(exclude=True)
    def delete(self, request):
        return _method_not_allowed("DELETE not allowed; use GET to download the template")
