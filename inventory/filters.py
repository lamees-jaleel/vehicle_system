"""FilterSet definitions for the inventory app."""

import django_filters

from inventory.models import FuelType, Vehicle


class VehicleFilter(django_filters.FilterSet):
    """Filter vehicles by brand, fuel type, and availability status."""

    brand = django_filters.CharFilter(
        field_name="brand",
        lookup_expr="iexact",
        label="Brand (case-insensitive exact match, e.g. Toyota)",
    )
    fuel_type = django_filters.ChoiceFilter(
        field_name="fuel_type",
        choices=FuelType.choices,
        label="Fuel type (Petrol, Diesel, Electric, Hybrid)",
    )
    is_available = django_filters.BooleanFilter(
        field_name="is_available",
        label="Availability status (true or false)",
    )

    class Meta:
        model = Vehicle
        fields = ["brand", "fuel_type", "is_available"]
