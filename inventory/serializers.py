"""DRF serializers for the inventory app."""

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from inventory.models import MIN_VEHICLE_YEAR, Booking, Vehicle
from inventory.services import (
    create_booking,
    has_overlapping_booking,
    update_booking,
    update_vehicle,
    validate_booking_inputs,
)


def _to_drf_validation_error(exc: DjangoValidationError) -> serializers.ValidationError:
    """Convert a Django ValidationError into a DRF ValidationError."""
    if hasattr(exc, "message_dict"):
        return serializers.ValidationError(exc.message_dict)
    return serializers.ValidationError(exc.messages)


class VehicleSerializer(serializers.ModelSerializer):
    """Serializer for creating, updating, and reading vehicles."""

    class Meta:
        model = Vehicle
        fields = [
            "id",
            "name",
            "brand",
            "year",
            "price_per_day",
            "fuel_type",
            "is_available",
        ]

    def validate_name(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Vehicle name cannot be blank.")
        return cleaned

    def validate_brand(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Vehicle brand cannot be blank.")
        return cleaned

    def validate_year(self, value: int) -> int:
        max_year = timezone.localdate().year + 1
        if not (MIN_VEHICLE_YEAR <= value <= max_year):
            raise serializers.ValidationError(
                f"Year must be between {MIN_VEHICLE_YEAR} and {max_year}."
            )
        return value

    def validate_price_per_day(self, value: Decimal) -> Decimal:
        if value <= Decimal("0.00"):
            raise serializers.ValidationError(
                "Price per day must be greater than zero."
            )
        return value

    def update(self, instance: Vehicle, validated_data: dict[str, Any]) -> Vehicle:
        try:
            return update_vehicle(
                instance,
                name=validated_data.get("name"),
                brand=validated_data.get("brand"),
                year=validated_data.get("year"),
                price_per_day=validated_data.get("price_per_day"),
                fuel_type=validated_data.get("fuel_type"),
                is_available=validated_data.get("is_available"),
            )
        except DjangoValidationError as exc:
            raise _to_drf_validation_error(exc) from exc


class BookingSerializer(serializers.ModelSerializer):
    """Serializer for bookings; delegates creation/updates to inventory.services."""

    total_amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        read_only=True,
    )

    class Meta:
        model = Booking
        fields = [
            "id",
            "vehicle",
            "customer_name",
            "customer_phone",
            "start_date",
            "end_date",
            "total_amount",
        ]
        read_only_fields = ["id", "total_amount"]

    def validate_customer_name(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Customer name cannot be blank.")
        return cleaned

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        instance: Booking | None = self.instance
        vehicle = attrs.get("vehicle", instance.vehicle if instance else None)
        customer_name = attrs.get(
            "customer_name", instance.customer_name if instance else ""
        )
        customer_phone = attrs.get(
            "customer_phone", instance.customer_phone if instance else ""
        )
        start_date = attrs.get("start_date", instance.start_date if instance else None)
        end_date = attrs.get("end_date", instance.end_date if instance else None)

        if start_date is not None and end_date is not None:
            check_past_start = instance is None or (
                "start_date" in attrs and attrs["start_date"] != instance.start_date
            )
            try:
                validate_booking_inputs(
                    customer_name=customer_name,
                    customer_phone=customer_phone,
                    start_date=start_date,
                    end_date=end_date,
                    check_past_start=check_past_start,
                )
            except DjangoValidationError as exc:
                raise _to_drf_validation_error(exc) from exc

            if vehicle is not None and has_overlapping_booking(
                vehicle=vehicle,
                start_date=start_date,
                end_date=end_date,
                exclude_booking_id=instance.pk if instance else None,
            ):
                raise serializers.ValidationError(
                    "This vehicle is already booked for the selected date range."
                )

        return attrs

    def create(self, validated_data: dict[str, Any]) -> Booking:
        # Never trust any client-supplied total_amount (already stripped by read_only).
        validated_data.pop("total_amount", None)
        try:
            return create_booking(
                vehicle=validated_data["vehicle"],
                customer_name=validated_data["customer_name"],
                customer_phone=validated_data["customer_phone"],
                start_date=validated_data["start_date"],
                end_date=validated_data["end_date"],
            )
        except DjangoValidationError as exc:
            raise _to_drf_validation_error(exc) from exc

    def update(self, instance: Booking, validated_data: dict[str, Any]) -> Booking:
        validated_data.pop("total_amount", None)
        try:
            return update_booking(
                instance,
                vehicle=validated_data.get("vehicle"),
                customer_name=validated_data.get("customer_name"),
                customer_phone=validated_data.get("customer_phone"),
                start_date=validated_data.get("start_date"),
                end_date=validated_data.get("end_date"),
            )
        except DjangoValidationError as exc:
            raise _to_drf_validation_error(exc) from exc
