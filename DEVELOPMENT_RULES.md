# Development Rules — Vehicle Inventory & Booking REST API

These rules keep the `vehicle_system` codebase consistent, clean, readable, and production-oriented across all phases of development.

## 1. Tech Stack & Dependencies

- **Python:** `3.15.3`
- **Django:** `6.1.4`
- **Django REST Framework:** `3.18.3`
- **Database:** PostgreSQL `19` via Psycopg 3 (`psycopg[binary]==3.3.10`)
- **Filtering:** `django-filter==26.2`
- **API Docs:** `drf-spectacular==0.30.0`
- **Config:** `django-environ==0.14.0`
- **WSGI Server:** `gunicorn==27.0.1`
- **Linter/Formatter:** `ruff==0.17.8`
- Always pin exact versions in `requirements.txt` and `requirements-dev.txt`.
- Do **not** add packages unless directly required by the assignment.

## 2. Architecture & Separation of Concerns

- **Project package (`vehicle_system/`):** Configuration, settings, WSGI/ASGI, and root URL routing only. No business logic here.
- **App package (`inventory/`):** Domain code organized by responsibility:
  - `models.py` — Database schema, choices (`models.TextChoices`), constraints, indexes, and `__str__`.
  - `services.py` — Business logic (booking creation, atomic locking, pricing calculation, availability updates).
  - `serializers.py` — Input/output representation and field/object validation.
  - `filters.py` — `django-filter` `FilterSet` classes.
  - `views.py` — Thin HTTP handlers that delegate business logic to `services.py`.
  - `urls.py` — Route declarations only.
  - `admin.py` — Django Admin registrations.
  - `tests/` or `tests.py` — Unit and API integration tests.
- Avoid unnecessary abstractions, base classes, repositories, or design patterns that do not solve a real problem in this assignment.

## 3. Coding Style & Quality

- Follow **PEP 8** and enforce it with **Ruff** (`ruff check .` and `ruff format --check .`).
- Use **line length 88** (Ruff/Black standard).
- Use **type hints** on all service functions, helpers, and non-trivial methods.
- Follow **DRY** (Don't Repeat Yourself) — centralize constants, choices, and calculations (e.g., total amount calculation lives in one place).
- Write clear, concise docstrings for public classes, functions, and complex logic; keep comments focused on *why*, not *what*.
- Keep functions small and single-purpose (SOLID: Single Responsibility).

## 4. Environment & Security Rules

- Never commit `.env`, secrets, passwords, database dumps, or local virtual environments (`.venv/`).
- Every new environment variable must be added to **both** `.env.example` (with a dummy value) and `vehicle_system/settings/`.
- Keep `DEBUG = False` by default in `base.py` and `production.py`; enable `DEBUG = True` only in `local.py` (still overridable via env).
- Never trust client-supplied `total_amount` — always calculate it on the server using `Decimal` arithmetic (never `float` for money).
- Never hardcode URLs, hosts, credentials, or secret keys.

## 5. Database & Business Logic Rules (for Phases 2–3)

- Use `DecimalField` for `price_per_day` and `total_amount`.
- Use `models.TextChoices` for `fuel_type` (`Petrol`, `Diesel`, `Electric`, `Hybrid`).
- Wrap booking creation in `transaction.atomic()` and lock the target `Vehicle` row with `select_for_update()` to prevent race-condition double bookings.
- Enforce these exact booking rules:
  1. No overlapping booking dates for the same vehicle.
  2. `total_amount = (end_date - start_date).days * price_per_day`.
  3. `start_date` cannot be in the past (`start_date >= today`).
  4. `end_date` must be strictly after `start_date` (`end_date > start_date`).
  5. `customer_phone` must be exactly 10 digits.
  6. Creating a booking sets the vehicle's `is_available = False`.
- Always commit generated migration files; never edit an already-applied migration.

## 6. API & Documentation Conventions

- Match the exact assignment endpoint paths:
  - `/api/vehicles/` and `/api/vehicles/<id>/`
  - `/api/bookings/` and `/api/bookings/<id>/`
- Support filtering on `/api/vehicles/` via `?brand=`, `?fuel_type=`, and `?is_available=`.
- Use appropriate HTTP status codes (`200`, `201`, `204`, `400`, `404`).
- Return clean, consistent DRF validation error messages.
- Keep OpenAPI schema accurate with `drf-spectacular` (`/api/schema/`, `/api/docs/`, `/api/redoc/`).

## 7. Git & Verification Workflow

- Work in small, focused phases.
- Before finishing any task/phase, run:
  1. `python manage.py check`
  2. `ruff check .`
  3. `ruff format --check .`
  4. `python manage.py test` (once tests exist)
- Use clear, descriptive commit messages (e.g., `chore: initialize Django project and PostgreSQL setup`).
