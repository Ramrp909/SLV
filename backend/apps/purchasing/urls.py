"""URLs for the purchasing app."""

from django.urls import path

from apps.purchasing.views import PurchaseDetailView, PurchaseListCreateView

app_name = "purchasing"

urlpatterns = [
    path("", PurchaseListCreateView.as_view(), name="purchase-list"),
    path("<int:pk>/", PurchaseDetailView.as_view(), name="purchase-detail"),
]
