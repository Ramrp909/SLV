"""URLs for the stock app."""

from django.urls import path

from apps.stock.views import AdjustmentView, MovementDetailView, MovementListView, OpeningView

app_name = "stock"

urlpatterns = [
    path("opening/", OpeningView.as_view(), name="stock-opening"),
    path("adjustments/", AdjustmentView.as_view(), name="stock-adjustment"),
    path("movements/", MovementListView.as_view(), name="stock-movement-list"),
    path("movements/<int:pk>/", MovementDetailView.as_view(), name="stock-movement-detail"),
]
