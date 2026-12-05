"""URLs for parties app."""

from django.urls import path

from apps.parties.views import (
    BrokerActivateView,
    BrokerDeactivateView,
    BrokerDetailView,
    BrokerListCreateView,
    CustomerActivateView,
    CustomerDeactivateView,
    CustomerDetailView,
    CustomerListCreateView,
)

app_name = "parties"

urlpatterns = [
    path("customers/", CustomerListCreateView.as_view(), name="customer-list"),
    path("customers/<int:pk>/", CustomerDetailView.as_view(), name="customer-detail"),
    path(
        "customers/<int:pk>/deactivate/",
        CustomerDeactivateView.as_view(),
        name="customer-deactivate",
    ),
    path(
        "customers/<int:pk>/activate/",
        CustomerActivateView.as_view(),
        name="customer-activate",
    ),
    path("brokers/", BrokerListCreateView.as_view(), name="broker-list"),
    path("brokers/<int:pk>/", BrokerDetailView.as_view(), name="broker-detail"),
    path(
        "brokers/<int:pk>/deactivate/",
        BrokerDeactivateView.as_view(),
        name="broker-deactivate",
    ),
    path(
        "brokers/<int:pk>/activate/",
        BrokerActivateView.as_view(),
        name="broker-activate",
    ),
]
