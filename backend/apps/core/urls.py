"""URLs for core app."""

from django.urls import path

from apps.core.views import (
    AuditLogView,
    GstRateDetailView,
    GstRateListView,
    HealthCheckView,
    ImportProductCommitView,
    ImportProductTemplateView,
    ImportProductValidateView,
    SettingsView,
)

app_name = "core"

urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health-check"),
    path("settings/", SettingsView.as_view(), name="settings"),
    path("settings/gst-rates/", GstRateListView.as_view(), name="gst-rate-list"),
    path("settings/gst-rates/<int:pk>/", GstRateDetailView.as_view(), name="gst-rate-detail"),
    path("audit-log/", AuditLogView.as_view(), name="audit-log"),
    path(
        "import/products/validate/",
        ImportProductValidateView.as_view(),
        name="import-product-validate",
    ),
    path(
        "import/products/commit/",
        ImportProductCommitView.as_view(),
        name="import-product-commit",
    ),
    path(
        "import/products/template/",
        ImportProductTemplateView.as_view(),
        name="import-product-template",
    ),
]
