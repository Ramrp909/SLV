"""Admin registration for parties app."""

from django.contrib import admin

from apps.parties.models import Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["name", "phone", "city", "state", "gstin", "is_active", "created_at"]
    list_filter = ["is_active", "state"]
    search_fields = ["name", "phone", "alt_phone", "gstin"]
    ordering = ["name"]
