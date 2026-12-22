"""Database models for the inventory app."""

import re
from decimal import Decimal

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import CheckConstraint, F, Func, Q, Value
from django.utils import timezone

MIN_VEHICLE_YEAR = 1886
PHONE_REGEX_PATTERN = r"^[0-9]{10}$"

phone_number_validator = RegexValidator(
    regex=PHONE_REGEX_PATTERN,
    message="Phone number must contain exactly 10 digits.",
)


class FuelType(models.TextChoices):
    """Supported fuel types for vehicles."""

    PETROL = "Petrol", "Petrol"
    DIESEL = "Diesel", "Diesel"
    ELECTRIC = "Electric", "Electric"
    HYBRID = "Hybrid", "Hybrid"


class Vehicle(models.Model):
    """Represents a vehicle available in the inventory."""

    name = models.CharField(max_length=120)
    brand = models.CharField(max_length=100)
    year = models.IntegerField()
    price_per_day = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    fuel_type = models.CharField(max_length=20, choices=FuelType.choices)
    is_available = models.BooleanField(default=True)
    manually_unavailable = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["brand", "name", "id"]
        indexes = [
            models.Index(fields=["brand"], name="vehicle_brand_idx"),
            models.Index(fields=["fuel_type"], name="vehicle_fuel_type_idx"),
            models.Index(fields=["is_available"], name="vehicle_is_available_idx"),
        ]
        constraints = [
            CheckConstraint(
                condition=Q(year__gte=MIN_VEHICLE_YEAR),
                name="vehicle_year_gte_1886",
            ),
            CheckConstraint(
                condition=Q(price_per_day__gt=Decimal("0.00")),
                name="vehicle_price_per_day_gt_zero",
            ),
            CheckConstraint(
                condition=Q(fuel_type__in=FuelType.values),
                name="vehicle_valid_fuel_type",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.brand} {self.name} ({self.year})"

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}

        if not self.name or not self.name.strip():
            errors["name"] = "Vehicle name cannot be blank."
        if not self.brand or not self.brand.strip():
            errors["brand"] = "Vehicle brand cannot be blank."

        max_year = timezone.localdate().year + 1
        if self.year is not None and not (MIN_VEHICLE_YEAR <= self.year <= max_year):
            errors["year"] = f"Year must be between {MIN_VEHICLE_YEAR} and {max_year}."

        if self.price_per_day is not None and self.price_per_day <= Decimal("0.00"):
            errors["price_per_day"] = "Price per day must be greater than zero."

        if errors:
            raise ValidationError(errors)


class Booking(models.Model):
    """Represents a reservation of a vehicle for a date range [start_date, end_date)."""

    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        related_name="bookings",
        # Covered by composite index booking_vehicle_dates_idx (vehicle, start_date, end_date).
        db_index=False,
    )
    customer_name = models.CharField(max_length=150)
    customer_phone = models.CharField(
        max_length=10,
        validators=[phone_number_validator],
    )
    start_date = models.DateField()
    end_date = models.DateField()
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        editable=False,
    )

    class Meta:
        ordering = ["-start_date", "-id"]
        indexes = [
            models.Index(
                fields=["vehicle", "start_date", "end_date"],
                name="booking_vehicle_dates_idx",
            ),
            models.Index(fields=["end_date"], name="booking_end_date_idx"),
        ]
        constraints = [
            CheckConstraint(
                condition=Q(end_date__gt=F("start_date")),
                name="booking_end_date_after_start_date",
            ),
            CheckConstraint(
                condition=Q(total_amount__gt=Decimal("0.00")),
                name="booking_total_amount_gt_zero",
            ),
            CheckConstraint(
                condition=Q(customer_phone__regex=PHONE_REGEX_PATTERN),
                name="booking_phone_exactly_10_digits",
            ),
            # Half-open daterange '[)' prevents overlapping/duplicate bookings
            # while allowing back-to-back bookings (end_date == next start_date).
            ExclusionConstraint(
                name="booking_no_overlapping_dates",
                expressions=[
                    (F("vehicle"), RangeOperators.EQUAL),
                    (
                        Func(
                            F("start_date"),
                            F("end_date"),
                            Value("[)"),
                            function="daterange",
                            output_field=DateRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ]

    def __str__(self) -> str:
        return (
            f"Booking #{self.pk or 'new'} - {self.vehicle} "
            f"({self.start_date} to {self.end_date})"
        )

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}

        if not self.customer_name or not self.customer_name.strip():
            errors["customer_name"] = "Customer name cannot be blank."

        if self.customer_phone is not None and not re.fullmatch(
            PHONE_REGEX_PATTERN, self.customer_phone
        ):
            errors["customer_phone"] = "Phone number must contain exactly 10 digits."

        if self.start_date is not None and self.end_date is not None:
            today = timezone.localdate()
            if self._state.adding and self.start_date < today:
                errors["start_date"] = "Start date cannot be in the past."
            if self.end_date <= self.start_date:
                errors["end_date"] = "End date must be strictly after start date."

        if errors:
            raise ValidationError(errors)

        # App-level overlap check provides a clear error message before DB constraint.
        if self.vehicle_id and self.start_date and self.end_date:
            overlapping = Booking.objects.filter(
                vehicle_id=self.vehicle_id,
                start_date__lt=self.end_date,
                end_date__gt=self.start_date,
            )
            if self.pk is not None:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    "This vehicle is already booked for the selected date range."
                )
