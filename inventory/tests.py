"""Focused tests for Phase 2 models, booking service, serializers, and admin."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connections
from django.db.models import ProtectedError
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from inventory.admin import BookingAdmin, BookingAdminForm, VehicleAdmin
from inventory.models import Booking, FuelType, Vehicle
from inventory.serializers import BookingSerializer, VehicleSerializer
from inventory.services import (
    calculate_total_amount,
    create_booking,
    delete_booking,
    delete_bookings,
    restore_expired_vehicle_availability,
    sync_vehicle_availability,
    update_booking,
    update_vehicle,
)


def _create_sample_vehicle(
    *,
    name: str = "Camry",
    brand: str = "Toyota",
    year: int = 2025,
    price_per_day: Decimal = Decimal("1500.00"),
    fuel_type: str = FuelType.HYBRID,
    is_available: bool = True,
) -> Vehicle:
    return Vehicle.objects.create(
        name=name,
        brand=brand,
        year=year,
        price_per_day=price_per_day,
        fuel_type=fuel_type,
        is_available=is_available,
    )


class VehicleModelAndConstraintTests(TestCase):
    """Tests for Vehicle model validation and database constraints."""

    def test_valid_vehicle_creation(self) -> None:
        vehicle = _create_sample_vehicle()
        self.assertTrue(vehicle.is_available)
        self.assertEqual(str(vehicle), "Toyota Camry (2025)")

    def test_negative_price_rejected_by_db_constraint(self) -> None:
        with self.assertRaises(IntegrityError):
            _create_sample_vehicle(price_per_day=Decimal("-100.00"))

    def test_invalid_fuel_type_rejected_by_db_constraint(self) -> None:
        with self.assertRaises(IntegrityError):
            _create_sample_vehicle(fuel_type="Hydrogen")

    def test_invalid_year_rejected_by_clean(self) -> None:
        vehicle = Vehicle(
            name="Model T",
            brand="Ford",
            year=1800,
            price_per_day=Decimal("500.00"),
            fuel_type=FuelType.PETROL,
        )
        with self.assertRaises(ValidationError) as ctx:
            vehicle.full_clean()
        self.assertIn("year", ctx.exception.message_dict)


class BookingServiceAndRulesTests(TestCase):
    """Tests for mandatory booking business rules in inventory.services."""

    def setUp(self) -> None:
        self.today = timezone.localdate()
        self.vehicle = _create_sample_vehicle(price_per_day=Decimal("1200.50"))

    def test_create_booking_calculates_total_and_marks_unavailable(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=3)

        booking = create_booking(
            vehicle=self.vehicle,
            customer_name="  Asha Rao  ",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )

        self.vehicle.refresh_from_db()
        self.assertEqual(booking.customer_name, "Asha Rao")
        self.assertEqual(booking.total_amount, Decimal("3601.50"))
        self.assertFalse(self.vehicle.is_available)

    def test_rejects_past_start_date(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            create_booking(
                vehicle=self.vehicle,
                customer_name="Ravi Kumar",
                customer_phone="9876543210",
                start_date=self.today - timedelta(days=1),
                end_date=self.today + timedelta(days=2),
            )
        self.assertIn("start_date", ctx.exception.message_dict)

    def test_rejects_end_date_not_after_start_date(self) -> None:
        start = self.today + timedelta(days=2)
        for end in (start, start - timedelta(days=1)):
            with self.subTest(end=end), self.assertRaises(ValidationError) as ctx:
                create_booking(
                    vehicle=self.vehicle,
                    customer_name="Ravi Kumar",
                    customer_phone="9876543210",
                    start_date=start,
                    end_date=end,
                )
            self.assertIn("end_date", ctx.exception.message_dict)

    def test_rejects_invalid_phone_numbers(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=2)
        for bad_phone in ("12345", "12345678901", "98765abcde", "98765-4321"):
            with (
                self.subTest(phone=bad_phone),
                self.assertRaises(ValidationError) as ctx,
            ):
                create_booking(
                    vehicle=self.vehicle,
                    customer_name="Ravi Kumar",
                    customer_phone=bad_phone,
                    start_date=start,
                    end_date=end,
                )
            self.assertIn("customer_phone", ctx.exception.message_dict)

    def test_rejects_duplicate_and_overlapping_bookings(self) -> None:
        start = self.today + timedelta(days=5)
        end = start + timedelta(days=4)
        create_booking(
            vehicle=self.vehicle,
            customer_name="User One",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )

        overlapping_ranges = [
            (start, end),  # Exact duplicate
            (start + timedelta(days=1), end + timedelta(days=2)),  # Tail overlap
            (start - timedelta(days=2), start + timedelta(days=2)),  # Head overlap
            (start - timedelta(days=1), end + timedelta(days=1)),  # Enclosing
            (start + timedelta(days=1), end - timedelta(days=1)),  # Inside
        ]
        for bad_start, bad_end in overlapping_ranges:
            with (
                self.subTest(start=bad_start, end=bad_end),
                self.assertRaises(ValidationError),
            ):
                create_booking(
                    vehicle=self.vehicle,
                    customer_name="User Two",
                    customer_phone="9123456789",
                    start_date=bad_start,
                    end_date=bad_end,
                )

    def test_allows_non_overlapping_future_and_back_to_back_bookings(self) -> None:
        first_start = self.today + timedelta(days=1)
        first_end = first_start + timedelta(days=3)
        create_booking(
            vehicle=self.vehicle,
            customer_name="First Customer",
            customer_phone="9876543210",
            start_date=first_start,
            end_date=first_end,
        )

        # Vehicle is now False, yet back-to-back future booking must succeed.
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_available)

        second_booking = create_booking(
            vehicle=self.vehicle,
            customer_name="Second Customer",
            customer_phone="9123456789",
            start_date=first_end,
            end_date=first_end + timedelta(days=2),
        )
        self.assertEqual(second_booking.total_amount, Decimal("2401.00"))

    def test_db_exclusion_constraint_blocks_overlapping_raw_insert(self) -> None:
        start = self.today + timedelta(days=10)
        end = start + timedelta(days=3)
        Booking.objects.create(
            vehicle=self.vehicle,
            customer_name="Direct One",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
            total_amount=Decimal("3601.50"),
        )

        with self.assertRaises(IntegrityError):
            Booking.objects.create(
                vehicle=self.vehicle,
                customer_name="Direct Two",
                customer_phone="9123456789",
                start_date=start + timedelta(days=1),
                end_date=end + timedelta(days=2),
                total_amount=Decimal("4802.00"),
            )

    def test_preserves_historical_booking_prices_after_vehicle_price_change(
        self,
    ) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=2)
        booking = create_booking(
            vehicle=self.vehicle,
            customer_name="Price Lock",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        self.assertEqual(booking.total_amount, Decimal("2401.00"))

        self.vehicle.price_per_day = Decimal("3000.00")
        self.vehicle.save(update_fields=["price_per_day"])

        # Existing booking remains untouched.
        booking.refresh_from_db()
        self.assertEqual(booking.total_amount, Decimal("2401.00"))

        # Updating dates on the same vehicle keeps the original daily rate (1200.50).
        updated = update_booking(booking, end_date=start + timedelta(days=4))
        self.assertEqual(updated.total_amount, Decimal("4802.00"))

        # New bookings use the new price_per_day (3000.00).
        new_booking = create_booking(
            vehicle=self.vehicle,
            customer_name="New Price",
            customer_phone="9123456789",
            start_date=start + timedelta(days=5),
            end_date=start + timedelta(days=7),
        )
        self.assertEqual(new_booking.total_amount, Decimal("6000.00"))

    def test_restores_availability_after_booking_expiry(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=2)
        create_booking(
            vehicle=self.vehicle,
            customer_name="Expiring Trip",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_available)

        # Before expiry, vehicle remains unavailable.
        self.assertEqual(
            restore_expired_vehicle_availability(
                reference_date=end - timedelta(days=1)
            ),
            0,
        )
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_available)

        # On/after end_date, booking is expired so vehicle becomes available.
        self.assertEqual(
            restore_expired_vehicle_availability(reference_date=end),
            1,
        )
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)

    def test_delete_booking_restores_availability_when_no_active_booking_remains(
        self,
    ) -> None:
        booking = create_booking(
            vehicle=self.vehicle,
            customer_name="Cancelled Trip",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=3),
        )
        delete_booking(booking)
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)

    def test_vehicle_cannot_be_deleted_when_bookings_exist(self) -> None:
        create_booking(
            vehicle=self.vehicle,
            customer_name="Protected History",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=2),
        )
        with self.assertRaises(ProtectedError):
            self.vehicle.delete()


class ConcurrentBookingTests(TransactionTestCase):
    """Verifies concurrent double-booking prevention on PostgreSQL."""

    def test_concurrent_overlapping_bookings_allow_only_one(self) -> None:
        vehicle = _create_sample_vehicle(price_per_day=Decimal("2000.00"))
        start = timezone.localdate() + timedelta(days=3)
        end = start + timedelta(days=2)

        def attempt_booking(phone: str) -> str:
            try:
                create_booking(
                    vehicle=vehicle,
                    customer_name="Concurrent User",
                    customer_phone=phone,
                    start_date=start,
                    end_date=end,
                )
                return "created"
            except ValidationError, IntegrityError:
                return "rejected"
            finally:
                # Close thread-local connection explicitly (CONN_MAX_AGE > 0).
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt_booking, ["9876543210", "9123456789"]))

        self.assertEqual(sorted(results), ["created", "rejected"])
        self.assertEqual(Booking.objects.filter(vehicle=vehicle).count(), 1)


class SerializerAndAdminRuleTests(TestCase):
    """Verifies serializers and Django Admin enforce the same business rules."""

    def setUp(self) -> None:
        self.today = timezone.localdate()
        self.vehicle = _create_sample_vehicle(price_per_day=Decimal("1000.00"))

    def test_booking_serializer_ignores_client_total_amount(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=4)
        serializer = BookingSerializer(
            data={
                "vehicle": self.vehicle.pk,
                "customer_name": "Meera Nair",
                "customer_phone": "9876543210",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "total_amount": "1.00",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        booking = serializer.save()
        self.assertEqual(booking.total_amount, Decimal("4000.00"))

    def test_vehicle_serializer_validates_price_and_brand(self) -> None:
        serializer = VehicleSerializer(
            data={
                "name": "Civic",
                "brand": "   ",
                "year": 2025,
                "price_per_day": "0.00",
                "fuel_type": FuelType.PETROL,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("brand", serializer.errors)
        self.assertIn("price_per_day", serializer.errors)

    def test_admin_form_rejects_overlapping_booking(self) -> None:
        start = self.today + timedelta(days=2)
        end = start + timedelta(days=3)
        create_booking(
            vehicle=self.vehicle,
            customer_name="Existing Admin",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )

        form = BookingAdminForm(
            data={
                "vehicle": self.vehicle.pk,
                "customer_name": "Bypass Attempt",
                "customer_phone": "9123456789",
                "start_date": (start + timedelta(days=1)).isoformat(),
                "end_date": (end + timedelta(days=1)).isoformat(),
            }
        )
        self.assertFalse(form.is_valid())

    def test_admin_save_model_calculates_total_and_updates_availability(self) -> None:
        site = AdminSite()
        model_admin = BookingAdmin(Booking, site)
        request = RequestFactory().post("/admin/inventory/booking/add/")
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=3)

        form = BookingAdminForm(
            data={
                "vehicle": self.vehicle.pk,
                "customer_name": "Admin Customer",
                "customer_phone": "9876543210",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        obj.total_amount = Decimal("1.00")  # Attempted tampering
        model_admin.save_model(request, obj, form, change=False)

        self.vehicle.refresh_from_db()
        self.assertEqual(obj.total_amount, Decimal("3000.00"))
        self.assertFalse(self.vehicle.is_available)


class VehicleAndBookingAPITests(APITestCase):
    """Focused API tests covering all 8 required endpoints and edge cases."""

    def setUp(self) -> None:
        self.today = timezone.localdate()
        self.toyota = _create_sample_vehicle(
            name="Camry",
            brand="Toyota",
            year=2025,
            price_per_day=Decimal("1500.00"),
            fuel_type=FuelType.HYBRID,
        )
        self.tesla = _create_sample_vehicle(
            name="Model 3",
            brand="Tesla",
            year=2026,
            price_per_day=Decimal("2500.00"),
            fuel_type=FuelType.ELECTRIC,
        )

    def test_vehicle_crud_endpoints(self) -> None:
        list_url = reverse("inventory:vehicle-list")
        # POST /api/vehicles/
        create_resp = self.client.post(
            list_url,
            {
                "name": "Civic",
                "brand": "Honda",
                "year": 2024,
                "price_per_day": "1200.00",
                "fuel_type": FuelType.PETROL,
                "is_available": True,
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        vehicle_id = create_resp.data["id"]

        # GET /api/vehicles/ (paginated + deterministic ordering)
        list_resp = self.client.get(list_url)
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.data["count"], 3)
        brands = [item["brand"] for item in list_resp.data["results"]]
        self.assertEqual(brands, ["Honda", "Tesla", "Toyota"])

        # GET /api/vehicles/{id}/
        detail_url = reverse("inventory:vehicle-detail", args=[vehicle_id])
        detail_resp = self.client.get(detail_url)
        self.assertEqual(detail_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_resp.data["name"], "Civic")

        # PUT /api/vehicles/{id}/
        update_resp = self.client.put(
            detail_url,
            {
                "name": "Civic RS",
                "brand": "Honda",
                "year": 2024,
                "price_per_day": "1400.00",
                "fuel_type": FuelType.PETROL,
                "is_available": True,
            },
            format="json",
        )
        self.assertEqual(update_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(update_resp.data["name"], "Civic RS")
        self.assertEqual(update_resp.data["price_per_day"], "1400.00")

        # DELETE /api/vehicles/{id}/
        delete_resp = self.client.delete(detail_url)
        self.assertEqual(delete_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Vehicle.objects.filter(pk=vehicle_id).exists())

    def test_vehicle_filtering_single_and_combined(self) -> None:
        list_url = reverse("inventory:vehicle-list")
        create_booking(
            vehicle=self.toyota,
            customer_name="Booked User",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=3),
        )

        by_brand = self.client.get(list_url, {"brand": "toyota"})
        self.assertEqual(by_brand.status_code, status.HTTP_200_OK)
        self.assertEqual(by_brand.data["count"], 1)
        self.assertEqual(by_brand.data["results"][0]["id"], self.toyota.pk)

        by_fuel = self.client.get(list_url, {"fuel_type": "Electric"})
        self.assertEqual(by_fuel.status_code, status.HTTP_200_OK)
        self.assertEqual(by_fuel.data["count"], 1)
        self.assertEqual(by_fuel.data["results"][0]["id"], self.tesla.pk)

        by_avail = self.client.get(list_url, {"is_available": "true"})
        self.assertEqual(by_avail.status_code, status.HTTP_200_OK)
        self.assertEqual(by_avail.data["count"], 1)
        self.assertEqual(by_avail.data["results"][0]["id"], self.tesla.pk)

        combined = self.client.get(
            list_url,
            {"brand": "Toyota", "fuel_type": "Hybrid", "is_available": "false"},
        )
        self.assertEqual(combined.status_code, status.HTTP_200_OK)
        self.assertEqual(combined.data["count"], 1)

    def test_expired_booking_availability_auto_restored_in_api(self) -> None:
        # Insert an already-expired booking directly while vehicle is marked unavailable.
        Booking.objects.create(
            vehicle=self.toyota,
            customer_name="Past Trip",
            customer_phone="9876543210",
            start_date=self.today - timedelta(days=5),
            end_date=self.today,
            total_amount=Decimal("7500.00"),
        )
        self.toyota.is_available = False
        self.toyota.save(update_fields=["is_available"])

        resp = self.client.get(
            reverse("inventory:vehicle-list"), {"is_available": "true"}
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        ids = [item["id"] for item in resp.data["results"]]
        self.assertIn(self.toyota.pk, ids)

    def test_vehicle_update_cannot_override_active_booking_availability(self) -> None:
        create_booking(
            vehicle=self.toyota,
            customer_name="Active Guest",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=4),
        )
        detail_url = reverse("inventory:vehicle-detail", args=[self.toyota.pk])
        resp = self.client.put(
            detail_url,
            {
                "name": "Camry",
                "brand": "Toyota",
                "year": 2025,
                "price_per_day": "1600.00",
                "fuel_type": FuelType.HYBRID,
                "is_available": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_available", resp.data)
        self.toyota.refresh_from_db()
        self.assertFalse(self.toyota.is_available)

    def test_protected_vehicle_delete_returns_409(self) -> None:
        create_booking(
            vehicle=self.toyota,
            customer_name="History Guest",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=3),
        )
        resp = self.client.delete(
            reverse("inventory:vehicle-detail", args=[self.toyota.pk])
        )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", resp.data)

    def test_booking_endpoints_rules_and_immutable_methods(self) -> None:
        list_url = reverse("inventory:booking-list")
        start = self.today + timedelta(days=2)
        end = start + timedelta(days=3)

        # POST /api/bookings/ (client sends fake total_amount)
        create_resp = self.client.post(
            list_url,
            {
                "vehicle": self.toyota.pk,
                "customer_name": "Asha Rao",
                "customer_phone": "9876543210",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "total_amount": "1.00",
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_resp.data["total_amount"], "4500.00")
        booking_id = create_resp.data["id"]

        # GET /api/bookings/ and GET /api/bookings/{id}/
        list_resp = self.client.get(list_url)
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.data["count"], 1)

        detail_url = reverse("inventory:booking-detail", args=[booking_id])
        detail_resp = self.client.get(detail_url)
        self.assertEqual(detail_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_resp.data["customer_name"], "Asha Rao")

        # Overlap rejected (400)
        overlap_resp = self.client.post(
            list_url,
            {
                "vehicle": self.toyota.pk,
                "customer_name": "Overlap User",
                "customer_phone": "9123456789",
                "start_date": (start + timedelta(days=1)).isoformat(),
                "end_date": (end + timedelta(days=1)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(overlap_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Unsupported booking modifications rejected (405)
        self.assertEqual(
            self.client.put(detail_url, {}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            self.client.patch(detail_url, {}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            self.client.delete(detail_url).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def test_booking_validation_errors(self) -> None:
        # Invalid phone fails with clear field error.
        phone_resp = self.client.post(
            reverse("inventory:booking-list"),
            {
                "vehicle": self.toyota.pk,
                "customer_name": "Bad Phone",
                "customer_phone": "12345",
                "start_date": (self.today + timedelta(days=1)).isoformat(),
                "end_date": (self.today + timedelta(days=3)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(phone_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("customer_phone", phone_resp.data)

        # Past start date and end date before start date are reported together.
        date_resp = self.client.post(
            reverse("inventory:booking-list"),
            {
                "vehicle": self.toyota.pk,
                "customer_name": "Bad Dates",
                "customer_phone": "9876543210",
                "start_date": (self.today - timedelta(days=1)).isoformat(),
                "end_date": (self.today - timedelta(days=2)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(date_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("start_date", date_resp.data)
        self.assertIn("end_date", date_resp.data)

    def test_openapi_schema_swagger_and_redoc_accessible(self) -> None:
        self.assertEqual(
            self.client.get(reverse("schema")).status_code, status.HTTP_200_OK
        )
        self.assertEqual(
            self.client.get(reverse("swagger-ui")).status_code, status.HTTP_200_OK
        )
        self.assertEqual(
            self.client.get(reverse("redoc")).status_code, status.HTTP_200_OK
        )


class Phase4EdgeCaseAndQATests(TestCase):
    """Additional edge-case, rollback, admin, serializer, and manual-hold tests."""

    def setUp(self) -> None:
        self.today = timezone.localdate()
        self.vehicle = _create_sample_vehicle(price_per_day=Decimal("999.99"))

    def test_pricing_decimal_precision_and_invalid_inputs(self) -> None:
        start = self.today + timedelta(days=1)
        self.assertEqual(
            calculate_total_amount(
                price_per_day=Decimal("999.99"),
                start_date=start,
                end_date=start + timedelta(days=3),
            ),
            Decimal("2999.97"),
        )
        self.assertEqual(
            calculate_total_amount(
                price_per_day=Decimal("100.33"),
                start_date=start,
                end_date=start + timedelta(days=7),
            ),
            Decimal("702.31"),
        )
        with self.assertRaises(ValidationError):
            calculate_total_amount(
                price_per_day=Decimal("100.00"),
                start_date=start,
                end_date=start,
            )
        with self.assertRaises(ValidationError):
            calculate_total_amount(
                price_per_day=Decimal("0.00"),
                start_date=start,
                end_date=start + timedelta(days=2),
            )

    def test_vehicle_model_clean_rejects_blank_fields_and_bad_price(self) -> None:
        bad = Vehicle(
            name="   ",
            brand="  ",
            year=2025,
            price_per_day=Decimal("0.00"),
            fuel_type=FuelType.PETROL,
        )
        with self.assertRaises(ValidationError) as ctx:
            bad.full_clean()
        self.assertEqual(
            set(ctx.exception.message_dict.keys()),
            {"name", "brand", "price_per_day"},
        )

    def test_booking_model_clean_catches_invalid_and_overlapping_data(self) -> None:
        bad = Booking(
            vehicle=self.vehicle,
            customer_name="  ",
            customer_phone="123",
            start_date=self.today - timedelta(days=2),
            end_date=self.today - timedelta(days=3),
            total_amount=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            bad.clean()
        self.assertEqual(
            set(ctx.exception.message_dict.keys()),
            {"customer_name", "customer_phone", "start_date", "end_date"},
        )

        start = self.today + timedelta(days=2)
        end = start + timedelta(days=3)
        create_booking(
            vehicle=self.vehicle,
            customer_name="First",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        overlap = Booking(
            vehicle=self.vehicle,
            customer_name="Second",
            customer_phone="9123456789",
            start_date=start + timedelta(days=1),
            end_date=end + timedelta(days=1),
            total_amount=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError):
            overlap.clean()
        self.assertIn("Booking #", str(overlap))

    def test_transaction_rollback_on_failure_during_create_booking(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=3)
        with (
            patch.object(Vehicle, "save", side_effect=DatabaseError("boom")),
            self.assertRaises(DatabaseError),
        ):
            create_booking(
                vehicle=self.vehicle,
                customer_name="Rollback User",
                customer_phone="9876543210",
                start_date=start,
                end_date=end,
            )
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)
        self.assertEqual(Booking.objects.count(), 0)

    def test_update_booking_vehicle_change_and_name_only_and_overlap(self) -> None:
        other = _create_sample_vehicle(
            name="Model Y",
            brand="Tesla",
            price_per_day=Decimal("2000.00"),
            fuel_type=FuelType.ELECTRIC,
        )
        start = self.today + timedelta(days=2)
        end = start + timedelta(days=2)
        booking = create_booking(
            vehicle=self.vehicle,
            customer_name="Original",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )

        # Updating customer_name only leaves total_amount unchanged.
        renamed = update_booking(booking, customer_name="  Updated Name  ")
        self.assertEqual(renamed.customer_name, "Updated Name")
        self.assertEqual(renamed.total_amount, Decimal("1999.98"))

        # Switching vehicle recalculates total using new vehicle's price & syncs both.
        moved = update_booking(renamed, vehicle=other)
        self.vehicle.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(moved.total_amount, Decimal("4000.00"))
        self.assertTrue(self.vehicle.is_available)
        self.assertFalse(other.is_available)

        # Overlapping update rejected.
        create_booking(
            vehicle=other,
            customer_name="Blocker",
            customer_phone="9123456789",
            start_date=end + timedelta(days=2),
            end_date=end + timedelta(days=4),
        )
        with self.assertRaises(ValidationError):
            update_booking(
                moved,
                start_date=end + timedelta(days=1),
                end_date=end + timedelta(days=3),
            )

    def test_bulk_delete_bookings_restores_availability(self) -> None:
        other = _create_sample_vehicle(name="Swift", brand="Suzuki")
        b1 = create_booking(
            vehicle=self.vehicle,
            customer_name="One",
            customer_phone="9876543210",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=2),
        )
        b2 = create_booking(
            vehicle=other,
            customer_name="Two",
            customer_phone="9123456789",
            start_date=self.today + timedelta(days=1),
            end_date=self.today + timedelta(days=2),
        )
        self.assertEqual(delete_bookings([]), 0)
        self.assertEqual(delete_bookings([b1, b2]), 2)
        self.vehicle.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)
        self.assertTrue(other.is_available)

    def test_manually_unavailable_vehicle_stays_unavailable(self) -> None:
        # Case 1: created manually unavailable with no bookings.
        offline = _create_sample_vehicle(
            name="Maintenance Car", brand="Ford", is_available=False
        )
        self.assertEqual(restore_expired_vehicle_availability(), 0)
        offline.refresh_from_db()
        self.assertFalse(offline.is_available)

        # Case 2: had an expired booking, then manually set unavailable via service.
        Booking.objects.create(
            vehicle=self.vehicle,
            customer_name="Old Trip",
            customer_phone="9876543210",
            start_date=self.today - timedelta(days=5),
            end_date=self.today,
            total_amount=Decimal("4999.95"),
        )
        update_vehicle(self.vehicle, is_available=False)
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.manually_unavailable)
        self.assertFalse(self.vehicle.is_available)

        self.assertEqual(restore_expired_vehicle_availability(), 0)
        self.assertFalse(sync_vehicle_availability(self.vehicle))
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_available)

        # Clearing manual hold restores availability cleanly.
        update_vehicle(self.vehicle, is_available=True)
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.manually_unavailable)
        self.assertTrue(self.vehicle.is_available)

    def test_price_update_on_booked_vehicle_does_not_set_manual_hold(self) -> None:
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=2)
        create_booking(
            vehicle=self.vehicle,
            customer_name="Active Guest",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        updated = update_vehicle(
            self.vehicle,
            price_per_day=Decimal("1200.00"),
            is_available=False,
        )
        self.assertFalse(updated.manually_unavailable)
        self.assertEqual(
            restore_expired_vehicle_availability(reference_date=end),
            1,
        )
        updated.refresh_from_db()
        self.assertTrue(updated.is_available)

    def test_admin_actions_and_booking_serializer_update(self) -> None:
        site = AdminSite()
        v_admin = VehicleAdmin(Vehicle, site)
        b_admin = BookingAdmin(Booking, site)
        rf = RequestFactory()

        # VehicleAdmin.save_model (create & update)
        new_vehicle = Vehicle(
            name="Admin Car",
            brand="Kia",
            year=2025,
            price_per_day=Decimal("1100.00"),
            fuel_type=FuelType.DIESEL,
            is_available=False,
        )
        v_admin.save_model(
            rf.post("/admin/inventory/vehicle/add/"), new_vehicle, None, change=False
        )
        self.assertTrue(new_vehicle.manually_unavailable)

        new_vehicle.is_available = True
        v_admin.save_model(
            rf.post(f"/admin/inventory/vehicle/{new_vehicle.pk}/change/"),
            new_vehicle,
            None,
            change=True,
        )
        new_vehicle.refresh_from_db()
        self.assertTrue(new_vehicle.is_available)
        self.assertFalse(new_vehicle.manually_unavailable)

        # BookingSerializer.update + BookingAdmin save/delete
        start = self.today + timedelta(days=1)
        end = start + timedelta(days=2)
        booking = create_booking(
            vehicle=self.vehicle,
            customer_name="Initial",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        serializer = BookingSerializer(
            booking,
            data={"customer_name": "Updated Via Serializer"},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        booking.refresh_from_db()
        self.assertEqual(booking.customer_name, "Updated Via Serializer")

        # BookingAdmin.save_model (change) & delete_model & delete_queryset
        b_admin.save_model(
            rf.post(f"/admin/inventory/booking/{booking.pk}/change/"),
            booking,
            None,
            change=True,
        )
        b_admin.delete_model(
            rf.post(f"/admin/inventory/booking/{booking.pk}/delete/"), booking
        )
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)

        b2 = create_booking(
            vehicle=self.vehicle,
            customer_name="Bulk Delete",
            customer_phone="9876543210",
            start_date=start,
            end_date=end,
        )
        b_admin.delete_queryset(
            rf.post("/admin/inventory/booking/"), Booking.objects.filter(pk=b2.pk)
        )
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_available)

        # VehicleSerializer invalid name/year/price checks
        bad_vs = VehicleSerializer(
            data={
                "name": "   ",
                "brand": "Honda",
                "year": 1800,
                "price_per_day": "-10.00",
                "fuel_type": FuelType.PETROL,
            }
        )
        self.assertFalse(bad_vs.is_valid())
        self.assertEqual(set(bad_vs.errors.keys()), {"name", "year", "price_per_day"})


class HealthCheckAndAPIQualityTests(APITestCase):
    """Tests for /health/, query efficiency, pagination, and API edge cases."""

    def test_health_check_ok_and_unhealthy_without_leak(self) -> None:
        ok_resp = self.client.get(reverse("health-check"))
        self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_resp.json(), {"status": "ok"})

        with patch("vehicle_system.views.connection.cursor") as mock_cursor:
            mock_cursor.side_effect = DatabaseError("secret-db-password")
            err_resp = self.client.get(reverse("health-check"))
        self.assertEqual(err_resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(err_resp.json(), {"status": "unhealthy"})
        self.assertNotIn("secret-db-password", err_resp.content.decode())

    def test_manually_unavailable_vehicle_not_restored_by_get_endpoints(self) -> None:
        offline = _create_sample_vehicle(
            name="Offline SUV", brand="Tata", is_available=False
        )
        list_resp = self.client.get(reverse("inventory:vehicle-list"))
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertFalse(list_resp.data["results"][0]["is_available"])

        detail_resp = self.client.get(
            reverse("inventory:vehicle-detail", args=[offline.pk])
        )
        self.assertEqual(detail_resp.status_code, status.HTTP_200_OK)
        self.assertFalse(detail_resp.data["is_available"])

    def test_booking_list_avoids_n_plus_one_queries(self) -> None:
        today = timezone.localdate()
        for idx in range(5):
            v = _create_sample_vehicle(name=f"Car {idx}", brand=f"Brand {idx}")
            create_booking(
                vehicle=v,
                customer_name=f"User {idx}",
                customer_phone="9876543210",
                start_date=today + timedelta(days=1),
                end_date=today + timedelta(days=2),
            )
        # 1 COUNT query (pagination) + 1 SELECT ... JOIN inventory_vehicle = 2 queries.
        with self.assertNumQueries(2):
            resp = self.client.get(reverse("inventory:booking-list"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["count"], 5)

    def test_pagination_404_and_invalid_filter_value(self) -> None:
        for idx in range(22):
            _create_sample_vehicle(name=f"Unit {idx:02d}", brand="Fleet")
        page1 = self.client.get(reverse("inventory:vehicle-list"))
        self.assertEqual(page1.status_code, status.HTTP_200_OK)
        self.assertEqual(page1.data["count"], 22)
        self.assertEqual(len(page1.data["results"]), 20)
        self.assertIsNotNone(page1.data["next"])

        page2 = self.client.get(page1.data["next"])
        self.assertEqual(page2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(page2.data["results"]), 2)

        self.assertEqual(
            self.client.get(
                reverse("inventory:vehicle-detail", args=[99999])
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(
                reverse("inventory:booking-detail", args=[99999])
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        bad_filter = self.client.get(
            reverse("inventory:vehicle-list"), {"fuel_type": "InvalidFuel"}
        )
        self.assertEqual(bad_filter.status_code, status.HTTP_400_BAD_REQUEST)
