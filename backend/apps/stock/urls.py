"""URLs for the stock app."""

from django.urls import path

from apps.stock.views import OpeningView

app_name = "stock"

urlpatterns = [
    path("opening/", OpeningView.as_view(), name="stock-opening"),
]
