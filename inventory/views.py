"""REST API views for the inventory app."""

from django.db.models import ProtectedError, QuerySet
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    OpenApiTypes,
    extend_schema,
    extend_schema_view,
)
from rest_framework import mixins, status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response

from inventory.filters import VehicleFilter
from inventory.models import Booking, FuelType, Vehicle
from inventory.serializers import BookingSerializer, VehicleSerializer
from inventory.services import restore_expired_vehicle_availability

VEHICLE_REQUEST_EXAMPLE = OpenApiExample(
    "Create Vehicle Request",
    value={
        "name": "Camry",
        "brand": "Toyota",
        "year": 2025,
        "price_per_day": "1500.00",
        "fuel_type": "Hybrid",
        "is_available": True,
    },
    request_only=True,
)

VEHICLE_RESPONSE_EXAMPLE = OpenApiExample(
    "Vehicle Response",
    value={
        "id": 1,
        "name": "Camry",
        "brand": "Toyota",
        "year": 2025,
        "price_per_day": "1500.00",
        "fuel_type": "Hybrid",
        "is_available": True,
    },
    response_only=True,
)

VEHICLE_VALIDATION_ERROR_EXAMPLE = OpenApiExample(
    "Validation Error",
    value={
        "brand": ["Vehicle brand cannot be blank."],
        "price_per_day": ["Price per day must be greater than zero."],
    },
    response_only=True,
    status_codes=["400"],
)

VEHICLE_CONFLICT_EXAMPLE = OpenApiExample(
    "Protected Vehicle Delete Error",
    value={"detail": "Cannot delete a vehicle with existing bookings."},
    response_only=True,
    status_codes=["409"],
)

BOOKING_REQUEST_EXAMPLE = OpenApiExample(
    "Create Booking Request",
    value={
        "vehicle": 1,
        "customer_name": "Asha Rao",
        "customer_phone": "9876543210",
        "start_date": "2027-01-10",
        "end_date": "2027-01-13",
    },
    request_only=True,
)

BOOKING_RESPONSE_EXAMPLE = OpenApiExample(
    "Booking Response",
    value={
        "id": 1,
        "vehicle": 1,
        "customer_name": "Asha Rao",
        "customer_phone": "9876543210",
        "start_date": "2027-01-10",
        "end_date": "2027-01-13",
        "total_amount": "4500.00",
    },
    response_only=True,
)

BOOKING_VALIDATION_ERROR_EXAMPLE = OpenApiExample(
    "Booking Rule Validation Error",
    value={
        "start_date": ["Start date cannot be in the past."],
        "end_date": ["End date must be strictly after start date."],
    },
    response_only=True,
    status_codes=["400"],
)

BOOKING_OVERLAP_ERROR_EXAMPLE = OpenApiExample(
    "Overlapping Booking Error",
    value={
        "non_field_errors": [
            "This vehicle is already booked for the selected date range."
        ]
    },
    response_only=True,
    status_codes=["400"],
)


@extend_schema_view(
    list=extend_schema(
        tags=["Vehicles"],
        summary="List vehicles",
        description=(
            "Returns a paginated list of vehicles ordered deterministically by "
            "`brand`, `name`, and `id`. Expired bookings are automatically checked "
            "before filtering so `is_available` is always up to date."
        ),
        parameters=[
            OpenApiParameter(
                name="brand",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description="Filter by brand (case-insensitive exact match, e.g. `Toyota`).",
            ),
            OpenApiParameter(
                name="fuel_type",
                type=OpenApiTypes.STR,
                enum=FuelType.values,
                location=OpenApiParameter.QUERY,
                description="Filter by fuel type (`Petrol`, `Diesel`, `Electric`, `Hybrid`).",
            ),
            OpenApiParameter(
                name="is_available",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                description="Filter by current availability (`true` or `false`).",
            ),
        ],
    ),
    create=extend_schema(
        tags=["Vehicles"],
        summary="Add a new vehicle",
        description="Creates a new vehicle in inventory.",
        examples=[
            VEHICLE_REQUEST_EXAMPLE,
            VEHICLE_RESPONSE_EXAMPLE,
            VEHICLE_VALIDATION_ERROR_EXAMPLE,
        ],
        responses={
            201: VehicleSerializer,
            400: OpenApiResponse(
                description="Validation error in submitted vehicle fields."
            ),
        },
    ),
    retrieve=extend_schema(
        tags=["Vehicles"],
        summary="Retrieve vehicle details",
        description=(
            "Returns details for a single vehicle. Automatically restores "
            "availability if all previous bookings for the vehicle have expired."
        ),
        examples=[VEHICLE_RESPONSE_EXAMPLE],
        responses={
            200: VehicleSerializer,
            404: OpenApiResponse(description="Vehicle not found."),
        },
    ),
    update=extend_schema(
        tags=["Vehicles"],
        summary="Update a vehicle",
        description=(
            "Updates vehicle details. Updating `price_per_day` preserves historical "
            "`total_amount` values on existing bookings. Attempting to set "
            "`is_available=true` while active or upcoming bookings exist returns 400."
        ),
        examples=[
            VEHICLE_REQUEST_EXAMPLE,
            VEHICLE_RESPONSE_EXAMPLE,
            VEHICLE_VALIDATION_ERROR_EXAMPLE,
        ],
        responses={
            200: VehicleSerializer,
            400: OpenApiResponse(
                description="Validation error or attempted override of booking availability."
            ),
            404: OpenApiResponse(description="Vehicle not found."),
        },
    ),
    partial_update=extend_schema(
        tags=["Vehicles"],
        summary="Partially update a vehicle",
        description=(
            "Partially updates selected vehicle fields while protecting active "
            "booking availability and preserving historical booking prices."
        ),
        responses={
            200: VehicleSerializer,
            400: OpenApiResponse(
                description="Validation error or attempted override of booking availability."
            ),
            404: OpenApiResponse(description="Vehicle not found."),
        },
    ),
    destroy=extend_schema(
        tags=["Vehicles"],
        summary="Delete a vehicle",
        description=(
            "Deletes a vehicle from inventory. Vehicles referenced by existing "
            "bookings are protected to preserve booking history and return 409 Conflict."
        ),
        examples=[VEHICLE_CONFLICT_EXAMPLE],
        responses={
            204: OpenApiResponse(description="Vehicle deleted successfully."),
            404: OpenApiResponse(description="Vehicle not found."),
            409: OpenApiResponse(
                description="Cannot delete a vehicle with existing bookings."
            ),
        },
    ),
)
class VehicleViewSet(viewsets.ModelViewSet):
    """CRUD and filtering endpoints for vehicles."""

    serializer_class = VehicleSerializer
    filterset_class = VehicleFilter

    def get_queryset(self) -> QuerySet[Vehicle]:
        return Vehicle.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        # Refresh expired bookings so list output and ?is_available filters stay accurate.
        restore_expired_vehicle_availability()
        return super().list(request, *args, **kwargs)

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        restore_expired_vehicle_availability()
        return super().retrieve(request, *args, **kwargs)

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "Cannot delete a vehicle with existing bookings."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    list=extend_schema(
        tags=["Bookings"],
        summary="List bookings",
        description=(
            "Returns a paginated list of bookings ordered deterministically by "
            "`-start_date` and `-id`."
        ),
    ),
    create=extend_schema(
        tags=["Bookings"],
        summary="Create a booking",
        description=(
            "Creates a booking atomically with row-level locking (`select_for_update`) "
            "and PostgreSQL date-range exclusion constraint.\n\n"
            "**Business rules enforced:**\n"
            "- No overlapping or duplicate date ranges (`[start_date, end_date)`). "
            "Back-to-back future bookings (`end_date == next start_date`) are allowed.\n"
            "- `start_date` cannot be in the past.\n"
            "- `end_date` must be strictly after `start_date`.\n"
            "- `customer_phone` must contain exactly 10 digits.\n"
            "- `total_amount = (end_date - start_date).days * vehicle.price_per_day` "
            "(calculated server-side with `Decimal`; client input is ignored).\n"
            "- Vehicle `is_available` is set to `false` after booking and restored "
            "automatically once all bookings for that vehicle expire."
        ),
        examples=[
            BOOKING_REQUEST_EXAMPLE,
            BOOKING_RESPONSE_EXAMPLE,
            BOOKING_VALIDATION_ERROR_EXAMPLE,
            BOOKING_OVERLAP_ERROR_EXAMPLE,
        ],
        responses={
            201: BookingSerializer,
            400: OpenApiResponse(
                description="Booking validation error or overlapping date range."
            ),
        },
    ),
    retrieve=extend_schema(
        tags=["Bookings"],
        summary="Retrieve booking details",
        description="Returns details for a single booking by ID.",
        examples=[BOOKING_RESPONSE_EXAMPLE],
        responses={
            200: BookingSerializer,
            404: OpenApiResponse(description="Booking not found."),
        },
    ),
)
class BookingViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """List, create, and retrieve endpoints for bookings (immutable via API)."""

    serializer_class = BookingSerializer

    def get_queryset(self) -> QuerySet[Booking]:
        return Booking.objects.select_related("vehicle")
