"""URLs for purchase returns, mounted at /api/v1/purchase-returns/ per Blueprint 8.4."""

from django.urls import path

from apps.purchasing.views import PurchaseReturnDetailView, PurchaseReturnListCreateView

app_name = "purchase-returns"

urlpatterns = [
    path("", PurchaseReturnListCreateView.as_view(), name="purchase-return-list"),
    path("<int:pk>/", PurchaseReturnDetailView.as_view(), name="purchase-return-detail"),
]
