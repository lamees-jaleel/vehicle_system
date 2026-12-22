"""Django admin configuration for the inventory app."""

from typing import Any

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.http import HttpRequest

from inventory.models import Booking, Vehicle
from inventory.services import (
    create_booking,
    delete_booking,
    delete_bookings,
    has_overlapping_booking,
    restore_expired_vehicle_availability,
    update_booking,
    update_vehicle,
    validate_booking_inputs,
)


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    """Admin interface for managing vehicle inventory."""

    list_display = (
        "id",
        "brand",
        "name",
        "year",
        "fuel_type",
        "price_per_day",
        "is_available",
    )
    list_filter = ("brand", "fuel_type", "is_available", "year")
    search_fields = ("name", "brand")
    ordering = ("brand", "name", "id")
    actions = ["restore_expired_availability"]

    def save_model(
        self,
        request: HttpRequest,
        obj: Vehicle,
        form: forms.ModelForm,
        change: bool,
    ) -> None:
        del request, form
        if change:
            saved = update_vehicle(
                obj,
                name=obj.name,
                brand=obj.brand,
                year=obj.year,
                price_per_day=obj.price_per_day,
                fuel_type=obj.fuel_type,
                is_available=obj.is_available,
            )
            obj.is_available = saved.is_available
            obj.manually_unavailable = saved.manually_unavailable
        else:
            obj.manually_unavailable = not obj.is_available
            obj.save()

    @admin.action(description="Restore availability for expired bookings")
    def restore_expired_availability(
        self, request: HttpRequest, queryset: QuerySet[Vehicle]
    ) -> None:
        del queryset
        updated = restore_expired_vehicle_availability()
        self.message_user(
            request,
            f"Restored availability for {updated} vehicle(s).",
        )


class BookingAdminForm(forms.ModelForm):
    """Admin form that enforces the same booking rules as the service layer."""

    class Meta:
        model = Booking
        fields = [
            "vehicle",
            "customer_name",
            "customer_phone",
            "start_date",
            "end_date",
        ]

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        vehicle = cleaned_data.get("vehicle")
        customer_name = cleaned_data.get("customer_name")
        customer_phone = cleaned_data.get("customer_phone")
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")

        if (
            vehicle is None
            or customer_name is None
            or customer_phone is None
            or start_date is None
            or end_date is None
        ):
            return cleaned_data

        is_new = self.instance.pk is None
        start_changed = is_new or start_date != self.instance.start_date
        validate_booking_inputs(
            customer_name=customer_name,
            customer_phone=customer_phone,
            start_date=start_date,
            end_date=end_date,
            check_past_start=start_changed,
        )

        if has_overlapping_booking(
            vehicle=vehicle,
            start_date=start_date,
            end_date=end_date,
            exclude_booking_id=self.instance.pk,
        ):
            raise ValidationError(
                "This vehicle is already booked for the selected date range."
            )

        return cleaned_data


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    """Admin interface for bookings; routes all writes through inventory.services."""

    form = BookingAdminForm
    list_display = (
        "id",
        "vehicle",
        "customer_name",
        "customer_phone",
        "start_date",
        "end_date",
        "total_amount",
    )
    list_filter = ("start_date", "end_date", "vehicle__brand")
    search_fields = (
        "customer_name",
        "customer_phone",
        "vehicle__name",
        "vehicle__brand",
    )
    readonly_fields = ("total_amount",)
    list_select_related = ("vehicle",)

    def save_model(
        self,
        request: HttpRequest,
        obj: Booking,
        form: BookingAdminForm,
        change: bool,
    ) -> None:
        del request, form
        if change:
            saved = update_booking(
                obj,
                vehicle=obj.vehicle,
                customer_name=obj.customer_name,
                customer_phone=obj.customer_phone,
                start_date=obj.start_date,
                end_date=obj.end_date,
            )
        else:
            saved = create_booking(
                vehicle=obj.vehicle,
                customer_name=obj.customer_name,
                customer_phone=obj.customer_phone,
                start_date=obj.start_date,
                end_date=obj.end_date,
            )
        obj.pk = saved.pk
        obj.total_amount = saved.total_amount

    def delete_model(self, request: HttpRequest, obj: Booking) -> None:
        del request
        delete_booking(obj)

    def delete_queryset(
        self, request: HttpRequest, queryset: QuerySet[Booking]
    ) -> None:
        del request
        delete_bookings(queryset)
