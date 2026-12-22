"""Shared base settings for the vehicle_system project."""

from pathlib import Path

import environ

# Build paths inside the project like this: BASE_DIR / "subdir".
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, []),
    DJANGO_CSRF_TRUSTED_ORIGINS=(list, []),
    DJANGO_TIME_ZONE=(str, "UTC"),
    DJANGO_CONN_MAX_AGE=(int, 60),
    POSTGRES_PORT=(int, 5432),
)

# Load variables from .env if present (OS/Docker env vars take precedence).
env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(env_file)

# Security
SECRET_KEY: str = env("DJANGO_SECRET_KEY")
DEBUG: bool = env("DJANGO_DEBUG")
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS")

# Application definition
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # Third-party apps
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    # Local apps
    "inventory.apps.InventoryConfig",
]

MIDDLEWARE: list[str] = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "vehicle_system.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "vehicle_system.wsgi.application"
ASGI_APPLICATION = "vehicle_system.asgi.application"

# Database — PostgreSQL 19 via Psycopg 3.
# Optional DATABASE_URL overrides individual POSTGRES_* variables (useful in cloud hosting).
if env("DATABASE_URL", default=""):
    DATABASES = {"default": env.db("DATABASE_URL")}
    DATABASES["default"]["ENGINE"] = "django.db.backends.postgresql"
    DATABASES["default"].setdefault("CONN_MAX_AGE", env.int("DJANGO_CONN_MAX_AGE"))
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("POSTGRES_DB"),
            "USER": env("POSTGRES_USER"),
            "PASSWORD": env("POSTGRES_PASSWORD"),
            "HOST": env("POSTGRES_HOST", default="localhost"),
            "PORT": env("POSTGRES_PORT"),
            "CONN_MAX_AGE": env.int("DJANGO_CONN_MAX_AGE"),
            "CONN_HEALTH_CHECKS": True,
        }
    }

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE: str = env("DJANGO_TIME_ZONE")
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Email (Django 6.1 MAILERS configuration)
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
}

# OpenAPI / Swagger documentation (drf-spectacular)
SPECTACULAR_SETTINGS = {
    "TITLE": "Vehicle Inventory & Booking API",
    "DESCRIPTION": (
        "Production-oriented REST API for managing vehicles, availability filtering, "
        "and bookings.\n\n"
        "### Pricing & Booking Rules\n"
        "- Booking ranges use half-open intervals `[start_date, end_date)`.\n"
        "- No overlapping or duplicate bookings are permitted for the same vehicle "
        "(enforced with row locking and a PostgreSQL exclusion constraint).\n"
        "- Non-overlapping and back-to-back future bookings are allowed.\n"
        "- `start_date` cannot be in the past; `end_date` must be strictly after `start_date`.\n"
        "- `customer_phone` must contain exactly 10 digits.\n"
        "- `total_amount = (end_date - start_date).days * vehicle.price_per_day` "
        "(server-calculated using `Decimal`; client input is ignored).\n"
        "- Creating a booking marks `is_available = false`. Availability is automatically "
        "restored once all bookings for the vehicle expire (`end_date <= today`).\n"
        "- Updating a vehicle's `price_per_day` never alters historical booking totals.\n"
        "- Vehicles with existing bookings cannot be deleted (`409 Conflict`)."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "TAGS": [
        {
            "name": "Vehicles",
            "description": "Manage vehicle inventory and filter by brand, fuel type, or availability.",
        },
        {
            "name": "Bookings",
            "description": "Create and inspect vehicle bookings with transactional validation.",
        },
    ],
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "displayRequestDuration": True,
        "tryItOutEnabled": True,
    },
}
