"""Business logic layer for vehicle bookings and availability."""

import re
from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from inventory.models import PHONE_REGEX_PATTERN, Booking, Vehicle


def calculate_total_amount(
    *,
    price_per_day: Decimal,
    start_date: date,
    end_date: date,
) -> Decimal:
    """Calculate total booking cost using Decimal arithmetic.

    Booking dates use the half-open interval [start_date, end_date), so the
    number of billable days is (end_date - start_date).days.
    """
    days = (end_date - start_date).days
    if days <= 0:
        raise ValidationError(
            {"end_date": "End date must be strictly after start date."}
        )
    if price_per_day <= Decimal("0.00"):
        raise ValidationError(
            {"price_per_day": "Price per day must be greater than zero."}
        )
    return (price_per_day * Decimal(days)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def validate_booking_inputs(
    *,
    customer_name: str,
    customer_phone: str,
    start_date: date,
    end_date: date,
    check_past_start: bool = True,
    reference_date: date | None = None,
) -> None:
    """Validate booking fields independent of database state."""
    errors: dict[str, str] = {}
    today = reference_date or timezone.localdate()

    if not customer_name or not customer_name.strip():
        errors["customer_name"] = "Customer name cannot be blank."

    if not re.fullmatch(PHONE_REGEX_PATTERN, customer_phone):
        errors["customer_phone"] = "Phone number must contain exactly 10 digits."

    if check_past_start and start_date < today:
        errors["start_date"] = "Start date cannot be in the past."

    if end_date <= start_date:
        errors["end_date"] = "End date must be strictly after start date."

    if errors:
        raise ValidationError(errors)


def has_overlapping_booking(
    *,
    vehicle: Vehicle,
    start_date: date,
    end_date: date,
    exclude_booking_id: int | None = None,
) -> bool:
    """Return True if any existing booking overlaps [start_date, end_date)."""
    queryset = Booking.objects.filter(
        vehicle=vehicle,
        start_date__lt=end_date,
        end_date__gt=start_date,
    )
    if exclude_booking_id is not None:
        queryset = queryset.exclude(pk=exclude_booking_id)
    return queryset.exists()


def sync_vehicle_availability(
    vehicle: Vehicle,
    *,
    reference_date: date | None = None,
) -> bool:
    """Synchronize a vehicle's is_available flag against active/upcoming bookings.

    A booking is active or upcoming while end_date > reference_date.
    Manually unavailable vehicles remain unavailable even after all bookings expire.
    """
    today = reference_date or timezone.localdate()
    has_active_booking = Booking.objects.filter(
        vehicle=vehicle,
        end_date__gt=today,
    ).exists()

    desired_availability = not (has_active_booking or vehicle.manually_unavailable)

    if vehicle.is_available != desired_availability:
        vehicle.is_available = desired_availability
        vehicle.save(update_fields=["is_available"])

    return vehicle.is_available


def restore_expired_vehicle_availability(
    *,
    reference_date: date | None = None,
) -> int:
    """Restore is_available=True only for vehicles whose bookings have all expired.

    Vehicles manually marked unavailable (either via manually_unavailable=True or
    created/set unavailable with no expired bookings) remain unavailable.
    """
    today = reference_date or timezone.localdate()
    expired_vehicle_ids = (
        Booking.objects.filter(end_date__lte=today)
        .values_list("vehicle_id", flat=True)
        .distinct()
    )
    active_vehicle_ids = (
        Booking.objects.filter(end_date__gt=today)
        .values_list("vehicle_id", flat=True)
        .distinct()
    )
    return (
        Vehicle.objects.filter(
            is_available=False,
            manually_unavailable=False,
            id__in=expired_vehicle_ids,
        )
        .exclude(id__in=active_vehicle_ids)
        .update(is_available=True)
    )


def update_vehicle(
    vehicle: Vehicle,
    *,
    name: str | None = None,
    brand: str | None = None,
    year: int | None = None,
    price_per_day: Decimal | None = None,
    fuel_type: str | None = None,
    is_available: bool | None = None,
    reference_date: date | None = None,
) -> Vehicle:
    """Update a vehicle atomically without overriding active booking availability."""
    today = reference_date or timezone.localdate()
    with transaction.atomic():
        locked_vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
        has_active_booking = Booking.objects.filter(
            vehicle=locked_vehicle,
            end_date__gt=today,
        ).exists()

        if is_available is True and has_active_booking:
            raise ValidationError(
                {
                    "is_available": (
                        "Cannot mark a vehicle as available while it has active "
                        "or upcoming bookings."
                    )
                }
            )

        if name is not None:
            locked_vehicle.name = name
        if brand is not None:
            locked_vehicle.brand = brand
        if year is not None:
            locked_vehicle.year = year
        if price_per_day is not None:
            locked_vehicle.price_per_day = price_per_day
        if fuel_type is not None:
            locked_vehicle.fuel_type = fuel_type
        if is_available is not None:
            locked_vehicle.is_available = is_available
            if is_available is True:
                locked_vehicle.manually_unavailable = False
            elif not has_active_booking:
                # Only treat False as a manual hold when no active booking caused it.
                locked_vehicle.manually_unavailable = True

        locked_vehicle.full_clean()
        locked_vehicle.save()
        return locked_vehicle


def create_booking(
    *,
    vehicle: Vehicle,
    customer_name: str,
    customer_phone: str,
    start_date: date,
    end_date: date,
    reference_date: date | None = None,
) -> Booking:
    """Create a booking atomically while preventing concurrent double bookings.

    Locks the target Vehicle row with SELECT ... FOR UPDATE so two concurrent
    requests for the same vehicle are serialized before checking date overlap.
    Non-overlapping future bookings are allowed even if is_available is False.
    """
    today = reference_date or timezone.localdate()
    cleaned_name = customer_name.strip()

    validate_booking_inputs(
        customer_name=cleaned_name,
        customer_phone=customer_phone,
        start_date=start_date,
        end_date=end_date,
        check_past_start=True,
        reference_date=today,
    )

    with transaction.atomic():
        locked_vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)

        if has_overlapping_booking(
            vehicle=locked_vehicle,
            start_date=start_date,
            end_date=end_date,
        ):
            raise ValidationError(
                "This vehicle is already booked for the selected date range."
            )

        total_amount = calculate_total_amount(
            price_per_day=locked_vehicle.price_per_day,
            start_date=start_date,
            end_date=end_date,
        )

        booking = Booking.objects.create(
            vehicle=locked_vehicle,
            customer_name=cleaned_name,
            customer_phone=customer_phone,
            start_date=start_date,
            end_date=end_date,
            total_amount=total_amount,
        )

        # Marking the vehicle unavailable immediately fulfills the booking rule
        # while still permitting valid non-overlapping future bookings.
        if locked_vehicle.is_available:
            locked_vehicle.is_available = False
            locked_vehicle.save(update_fields=["is_available"])

        return booking


def update_booking(
    booking: Booking,
    *,
    vehicle: Vehicle | None = None,
    customer_name: str | None = None,
    customer_phone: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    reference_date: date | None = None,
) -> Booking:
    """Update an existing booking atomically while preserving historical prices.

    If the vehicle is unchanged, historical pricing is preserved:
    - If dates are unchanged, total_amount stays exactly the same.
    - If dates change, the booking's original per-day rate is reused.
    If the vehicle changes, the new vehicle's price_per_day is used.
    """
    today = reference_date or timezone.localdate()

    with transaction.atomic():
        existing = Booking.objects.get(pk=booking.pk)
        previous_vehicle_id = existing.vehicle_id
        target_vehicle_id = vehicle.pk if vehicle is not None else existing.vehicle_id

        # Lock vehicles in ascending primary-key order to prevent deadlocks.
        vehicle_ids = sorted({previous_vehicle_id, target_vehicle_id})
        locked_vehicles = {
            item.pk: item
            for item in Vehicle.objects.select_for_update()
            .filter(pk__in=vehicle_ids)
            .order_by("pk")
        }
        locked_target = locked_vehicles[target_vehicle_id]

        new_name = (
            customer_name.strip()
            if customer_name is not None
            else existing.customer_name
        )
        new_phone = (
            customer_phone if customer_phone is not None else existing.customer_phone
        )
        new_start = start_date if start_date is not None else existing.start_date
        new_end = end_date if end_date is not None else existing.end_date

        start_changed = new_start != existing.start_date
        validate_booking_inputs(
            customer_name=new_name,
            customer_phone=new_phone,
            start_date=new_start,
            end_date=new_end,
            check_past_start=start_changed,
            reference_date=today,
        )

        if has_overlapping_booking(
            vehicle=locked_target,
            start_date=new_start,
            end_date=new_end,
            exclude_booking_id=existing.pk,
        ):
            raise ValidationError(
                "This vehicle is already booked for the selected date range."
            )

        dates_changed = new_start != existing.start_date or new_end != existing.end_date
        vehicle_changed = target_vehicle_id != previous_vehicle_id

        if vehicle_changed:
            new_total = calculate_total_amount(
                price_per_day=locked_target.price_per_day,
                start_date=new_start,
                end_date=new_end,
            )
        elif dates_changed:
            original_days = (existing.end_date - existing.start_date).days
            original_rate = existing.total_amount / Decimal(original_days)
            new_total = calculate_total_amount(
                price_per_day=original_rate,
                start_date=new_start,
                end_date=new_end,
            )
        else:
            new_total = existing.total_amount

        existing.vehicle = locked_target
        existing.customer_name = new_name
        existing.customer_phone = new_phone
        existing.start_date = new_start
        existing.end_date = new_end
        existing.total_amount = new_total
        existing.save()

        for locked_vehicle in locked_vehicles.values():
            sync_vehicle_availability(locked_vehicle, reference_date=today)

        return existing


def delete_booking(
    booking: Booking,
    *,
    reference_date: date | None = None,
) -> None:
    """Delete a booking and restore vehicle availability if no active bookings remain."""
    today = reference_date or timezone.localdate()
    with transaction.atomic():
        locked_vehicle = Vehicle.objects.select_for_update().get(pk=booking.vehicle_id)
        booking.delete()
        sync_vehicle_availability(locked_vehicle, reference_date=today)


def delete_bookings(
    bookings: Iterable[Booking],
    *,
    reference_date: date | None = None,
) -> int:
    """Delete multiple bookings atomically and resync every affected vehicle."""
    today = reference_date or timezone.localdate()
    booking_list = list(bookings)
    if not booking_list:
        return 0

    booking_ids = [item.pk for item in booking_list]
    vehicle_ids = sorted({item.vehicle_id for item in booking_list})

    with transaction.atomic():
        locked_vehicles = list(
            Vehicle.objects.select_for_update()
            .filter(pk__in=vehicle_ids)
            .order_by("pk")
        )
        deleted_count, _ = Booking.objects.filter(pk__in=booking_ids).delete()
        for locked_vehicle in locked_vehicles:
            sync_vehicle_availability(locked_vehicle, reference_date=today)
        return deleted_count
