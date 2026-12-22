# Vehicle Inventory & Booking REST API

A Django REST Framework backend for managing vehicle inventory, filtering vehicles by attributes, and creating conflict-free bookings with server-side pricing, transactional locking, and PostgreSQL range constraints.

Built for the Vynzora Django Developer Backend Task by **Lamees Jaleel**.

---

## Live Demo

| Service | URL |
| --- | --- |
| **Live API** | https://vehicle-inventory-api-ija7.onrender.com/api/ |
| **Swagger UI** | https://vehicle-inventory-api-ija7.onrender.com/api/docs/ |
| **ReDoc** | https://vehicle-inventory-api-ija7.onrender.com/api/redoc/ |
| **Health Check** | https://vehicle-inventory-api-ija7.onrender.com/health/ |

> **Free-tier notice:** This deployment runs on Render's free tier (the web service sleeps after 15 minutes of inactivity, so the first request may take ~30–60 seconds to wake up) and uses a temporary free Render PostgreSQL database (expires 30 days after creation).

---

## Features

- Full CRUD API for vehicles (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`) with case-insensitive `brand` filtering, `fuel_type` filtering, `is_available` filtering, and combined filters.
- Immutable booking API (`GET` list, `POST` create, `GET` detail; `PUT`/`PATCH`/`DELETE` return `405 Method Not Allowed`).
- Atomic booking creation using `transaction.atomic()` and `select_for_update()` row locking.
- Database-level double-booking protection via PostgreSQL `ExclusionConstraint` (`btree_gist` + half-open `daterange('[)')`).
- Server-side `Decimal` pricing (`days * price_per_day`) ignoring any client-supplied `total_amount`.
- Historical booking price preservation when `vehicle.price_per_day` is updated.
- Automatic availability restoration when all bookings expire, while preserving manual unavailability holds.
- Protected vehicle deletion returning `409 Conflict` when bookings exist.
- Pagination (`PAGE_SIZE = 20`) and deterministic ordering (`brand, name, id` for vehicles; `-start_date, -id` for bookings).
- Query optimization (`select_related("vehicle")` on bookings, composite index on `(vehicle, start_date, end_date)`, redundant FK index removed).
- OpenAPI 3.0.3 schema, Swagger UI (with Try It Out), ReDoc, and an importable Postman v2.1 collection with dynamic future dates.
- Lightweight `GET /health/` endpoint checking PostgreSQL connectivity without exposing internal details.
- Split Django settings (`base.py`, `local.py`, `production.py`), WhiteNoise static file serving, Gunicorn, Docker Compose, GitHub Actions CI, and Render Blueprint (`render.yaml`).

---

## Tech Stack

| Component | Version |
| --- | --- |
| Python | `3.15.3` |
| Django | `6.1.4` |
| Django REST Framework | `3.18.3` |
| PostgreSQL | `19` (`postgres:19-alpine`) |
| Psycopg 3 | `3.3.10` (`psycopg[binary]`) |
| django-filter | `26.2` |
| drf-spectacular | `0.30.0` |
| django-environ | `0.14.0` |
| WhiteNoise | `6.12.0` |
| Gunicorn | `27.0.1` |
| Ruff | `0.17.8` |
| Coverage.py | `7.18.0` |
| Docker / Compose | `29.9.2` / `v5.6.1` |

---

## Architecture

```mermaid
flowchart LR
    Client["Client (Swagger / Postman / Frontend)"] --> Gunicorn["Gunicorn WSGI Server"]
    Gunicorn --> Middleware["Django + WhiteNoise Middleware"]
    Middleware --> URLs["vehicle_system/urls.py"]
    URLs --> Health["GET /health/"]
    URLs --> Docs["drf-spectacular (/api/schema/, /api/docs/, /api/redoc/)"]
    URLs --> Admin["Django Admin (/admin/)"]
    URLs --> Views["inventory/views.py (ViewSets + DefaultRouter)"]
    Views --> Filters["inventory/filters.py (VehicleFilter)"]
    Views --> Serializers["inventory/serializers.py"]
    Serializers --> Services["inventory/services.py (Business Logic + Locking)"]
    Admin --> Services
    Services --> Models["inventory/models.py"]
    Models --> Postgres[("PostgreSQL 19 (btree_gist)")]
```

### Entity-Relationship Diagram

```mermaid
erDiagram
    VEHICLE ||--o{ BOOKING : "has (PROTECT)"
    VEHICLE {
        bigint id PK
        varchar name
        varchar brand
        integer year
        decimal price_per_day
        varchar fuel_type
        boolean is_available
        boolean manually_unavailable
    }
    BOOKING {
        bigint id PK
        bigint vehicle_id FK
        varchar customer_name
        varchar customer_phone
        date start_date
        date end_date
        decimal total_amount
    }
```

> `manually_unavailable` is an internal server-side flag (not exposed in API responses) used to distinguish manual unavailability holds from automatic booking unavailability.

---

## Folder Structure

```text
.
├── .github/workflows/ci.yml           # GitHub Actions CI pipeline
├── .dockerignore
├── .env.example                       # Sample environment variables template
├── .gitignore
├── DEVELOPMENT_RULES.md               # Engineering and consistency standards
├── Dockerfile                         # Python 3.15.3-slim production image
├── docker-compose.yml                 # PostgreSQL 19 + Django web stack
├── manage.py
├── postman/
│   └── vehicle_inventory_api.postman_collection.json
├── pyproject.toml                     # Ruff and Coverage.py configuration
├── render.yaml                        # Render free Docker Blueprint
├── requirements.txt                   # Pinned runtime dependencies
├── requirements-dev.txt               # Dev dependencies (Ruff, Coverage.py)
├── vehicle_system/                    # Project configuration package
│   ├── asgi.py
│   ├── wsgi.py
│   ├── urls.py                        # Root routes (health, admin, api, docs)
│   ├── views.py                       # Lightweight /health/ check
│   └── settings/
│       ├── base.py
│       ├── local.py
│       └── production.py
└── inventory/                         # Domain application
    ├── admin.py                       # Admin enforcing service-layer rules
    ├── apps.py
    ├── filters.py                     # VehicleFilter (django-filter)
    ├── migrations/
    │   ├── 0001_initial.py
    │   └── 0002_vehicle_manually_unavailable_alter_booking_vehicle.py
    ├── models.py                      # Vehicle & Booking models + constraints
    ├── serializers.py                 # DRF serializers & validation
    ├── services.py                    # Transactional booking & availability logic
    ├── tests.py                       # Unit, concurrency, API, and QA tests
    ├── urls.py                        # DRF DefaultRouter registration
    └── views.py                       # ViewSets + OpenAPI annotations
```

---

## Setup & Installation

### Option 1: Docker Compose (Recommended)

Requires Docker Desktop (or Docker Engine with Compose).

1. **Clone the repository:**
   ```bash
   git clone <your-repo-url>
   cd <repo-folder>
   ```
2. **Create your local `.env` file from the template:**
   ```bash
   cp .env.example .env
   ```
   On Windows PowerShell:
   ```powershell
   Copy-Item .env.example .env
   ```
   Update `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD` with strong random values. You can generate a secret key with:
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```
3. **Build and start PostgreSQL 19 and the Django API:**
   ```bash
   docker compose up -d --build
   ```
4. **Apply database migrations:**
   ```bash
   docker compose exec web python manage.py migrate
   ```
5. **(Optional) Create an admin superuser:**
   ```bash
   docker compose exec web python manage.py createsuperuser
   ```
6. **Verify the running stack:**
   - Health check: http://127.0.0.1:8000/health/
   - Swagger UI: http://127.0.0.1:8000/api/docs/
   - ReDoc: http://127.0.0.1:8000/api/redoc/
   - OpenAPI schema: http://127.0.0.1:8000/api/schema/
   - Django Admin: http://127.0.0.1:8000/admin/

### Option 2: Local Virtual Environment

Requires Python `3.15.3` and a running PostgreSQL `19` instance with `libpq` installed.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

> On Windows hosts with strict Application Control policies (e.g., Smart App Control) blocking unsigned `psycopg_binary` DLLs, use **Docker Compose** (Option 1) or install official signed PostgreSQL binaries providing `libpq.dll`.

---

## Environment Variables

See [`.env.example`](.env.example) for the complete template.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | Yes | — | Strong random secret (must be >=32 chars in production; placeholders rejected). |
| `DJANGO_DEBUG` | No | `False` (`True` in `local.py`) | Enables debug mode locally. Always forced `False` in `production.py`. |
| `DJANGO_SETTINGS_MODULE` | No | `vehicle_system.settings.local` | Use `vehicle_system.settings.production` in production. |
| `DJANGO_ALLOWED_HOSTS` | Yes (prod) | `[]` (`localhost,127.0.0.1` in `local.py`) | Comma-separated allowed hostnames. |
| `DJANGO_TIME_ZONE` | No | `UTC` | Time zone used by `timezone.localdate()` for booking rules. |
| `POSTGRES_DB` | Yes (if no `DATABASE_URL`) | — | PostgreSQL database name. |
| `POSTGRES_USER` | Yes (if no `DATABASE_URL`) | — | PostgreSQL username. |
| `POSTGRES_PASSWORD` | Yes (if no `DATABASE_URL`) | — | PostgreSQL password. |
| `POSTGRES_HOST` | No | `localhost` | Database host (`db` inside Docker Compose). |
| `POSTGRES_PORT` | No | `5432` | Database port. |
| `DATABASE_URL` | Optional | — | Overrides `POSTGRES_*` variables (recommended for Render PostgreSQL). |
| `RENDER_EXTERNAL_HOSTNAME` | Optional (prod) | `""` | Auto-injected by Render; added to `ALLOWED_HOSTS` and as `https://...` in `CSRF_TRUSTED_ORIGINS`. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Optional (prod) | `[]` | Comma-separated HTTPS origins (e.g., `https://your-app.onrender.com`). |
| `DJANGO_SECURE_SSL_REDIRECT` | Optional (prod) | `True` | Redirect HTTP requests to HTTPS. |
| `DJANGO_SECURE_HSTS_SECONDS` | Optional (prod) | `31536000` | HTTP Strict Transport Security duration. |
| `DJANGO_CONN_MAX_AGE` | Optional | `60` | Persistent DB connection lifetime in seconds. |
| `DJANGO_THROTTLE_ANON_RATE` | Optional (prod) | `120/minute` | Anonymous API rate limit in production. |
| `GUNICORN_WORKERS` | Optional | `3` (`2` in `render.yaml`) | Number of Gunicorn worker processes. |

---

## Database Migration Commands

```bash
# Check for unapplied model changes
docker compose exec web python manage.py makemigrations --check --dry-run

# Create a new migration after model edits
docker compose exec web python manage.py makemigrations inventory

# Apply migrations to PostgreSQL
docker compose exec web python manage.py migrate

# View applied migrations
docker compose exec web python manage.py showmigrations
```

---

## API Endpoints

| Method | Endpoint | Description | Success Status |
| --- | --- | --- | --- |
| `GET` | `/health/` | Liveness/readiness DB check (`SELECT 1`) | `200` (`503` if DB down) |
| `GET` | `/api/vehicles/` | List vehicles (paginated, supports filters) | `200` |
| `POST` | `/api/vehicles/` | Create a new vehicle | `201` |
| `GET` | `/api/vehicles/{id}/` | Retrieve vehicle details | `200` |
| `PUT` | `/api/vehicles/{id}/` | Update a vehicle | `200` |
| `PATCH` | `/api/vehicles/{id}/` | Partially update a vehicle | `200` |
| `DELETE` | `/api/vehicles/{id}/` | Delete an unbooked vehicle (`409` if bookings exist) | `204` |
| `GET` | `/api/bookings/` | List bookings (paginated) | `200` |
| `POST` | `/api/bookings/` | Create a booking | `201` |
| `GET` | `/api/bookings/{id}/` | Retrieve booking details | `200` |
| `GET` | `/api/schema/` | Download OpenAPI 3.0.3 schema (YAML) | `200` |
| `GET` | `/api/docs/` | Interactive Swagger UI | `200` |
| `GET` | `/api/redoc/` | ReDoc API documentation | `200` |

### Supported Vehicle Filters

- `/api/vehicles/?brand=Toyota` (case-insensitive exact match)
- `/api/vehicles/?fuel_type=Electric` (`Petrol`, `Diesel`, `Electric`, `Hybrid`)
- `/api/vehicles/?is_available=true` (`true` or `false`)
- Combined: `/api/vehicles/?brand=Toyota&fuel_type=Hybrid&is_available=false`

`PUT`, `PATCH`, and `DELETE` on `/api/bookings/{id}/` are intentionally disabled and return `405 Method Not Allowed`.

---

## Sample JSON Requests & Responses

### Create Vehicle (`POST /api/vehicles/`)

Request:
```json
{
  "name": "Camry",
  "brand": "Toyota",
  "year": 2025,
  "price_per_day": "1500.00",
  "fuel_type": "Hybrid",
  "is_available": true
}
```

Response (`201 Created`):
```json
{
  "id": 1,
  "name": "Camry",
  "brand": "Toyota",
  "year": 2025,
  "price_per_day": "1500.00",
  "fuel_type": "Hybrid",
  "is_available": true
}
```

### Create Booking (`POST /api/bookings/`)

Request:
```json
{
  "vehicle": 1,
  "customer_name": "Asha Rao",
  "customer_phone": "9876543210",
  "start_date": "2027-01-10",
  "end_date": "2027-01-13"
}
```

Response (`201 Created`):
```json
{
  "id": 1,
  "vehicle": 1,
  "customer_name": "Asha Rao",
  "customer_phone": "9876543210",
  "start_date": "2027-01-10",
  "end_date": "2027-01-13",
  "total_amount": "4500.00"
}
```

---

## Booking Rules, Pricing & Concurrency

### Business Rules

1. **No overlapping or duplicate bookings:** Dates use the half-open interval `[start_date, end_date)`. Two bookings overlap if `start1 < end2 AND end1 > start2`. Back-to-back future bookings (`end_date == next start_date`) are allowed.
2. **Server-side pricing:** `total_amount = (end_date - start_date).days * vehicle.price_per_day`, computed using `Decimal` arithmetic (`ROUND_HALF_UP` to 2 decimal places). Any client-supplied `total_amount` is ignored (`read_only=True`).
3. **Date validation:** `start_date` cannot be earlier than `timezone.localdate()`; `end_date` must be strictly after `start_date`.
4. **Phone validation:** `customer_phone` must contain exactly 10 ASCII digits (`^[0-9]{10}$`).
5. **Availability lifecycle:** Creating a booking sets `vehicle.is_available = False`. When all bookings for that vehicle have expired (`end_date <= today`), availability is restored automatically on vehicle `GET` requests unless `manually_unavailable` is set. Updating a vehicle to `is_available = True` while active/upcoming bookings exist returns `400 Bad Request`.
6. **Historical price preservation:** Updating `vehicle.price_per_day` never modifies existing `Booking.total_amount` values.
7. **History protection:** `Booking.vehicle` uses `on_delete=models.PROTECT`. Attempting to delete a vehicle with existing bookings returns `409 Conflict`.

### Concurrency Protection

Double-booking prevention works at two independent layers:

1. **Application layer (`inventory/services.py`):** `create_booking()` runs inside `transaction.atomic()` and locks the target `Vehicle` row with `SELECT ... FOR UPDATE`. Concurrent requests for the same vehicle execute sequentially, so the second request sees the first committed booking and receives a `400` validation error.
2. **Database layer (`inventory/models.py`):** A PostgreSQL `ExclusionConstraint` backed by the `btree_gist` extension enforces uniqueness across `(vehicle_id =, daterange(start_date, end_date, '[)') &&)`. Even direct SQL inserts bypassing Django cannot store overlapping bookings.

---

## Testing & Verification

### Swagger UI

Open http://127.0.0.1:8000/api/docs/ — "Try it out" is enabled by default for every endpoint.

### Postman Collection

Import [`postman/vehicle_inventory_api.postman_collection.json`](postman/vehicle_inventory_api.postman_collection.json) into Postman or run it with Newman:

```bash
npx --yes newman run postman/vehicle_inventory_api.postman_collection.json
```

A collection-level pre-request script calculates dynamic future dates relative to today, and test scripts verify HTTP status codes and server-computed totals.

### Automated Tests, Coverage & Linting

```bash
# System and database checks
docker compose exec web python manage.py check --database default
docker compose exec web python manage.py check --deploy   # with production env vars

# OpenAPI schema validation
docker compose exec web python manage.py spectacular --validate --fail-on-warn

# Full test suite (includes PostgreSQL concurrency test)
docker compose exec web python manage.py test inventory --verbosity=2 --noinput

# Ruff lint and format checks (local dev env)
ruff check .
ruff format --check .
```

### Latest Verified Results

- **Automated tests:** `41/41` passed against PostgreSQL 19 (including concurrent double-booking, transaction rollback, manual unavailability, historical pricing, N+1 query count, and `/health/` checks).
- **Coverage:** `96%` total across `inventory` and `vehicle_system` (measured with `coverage.py 7.18.0`; target `>=90%`).
- **Postman / Newman:** `20/20` requests and `29/29` assertions passed (`0` failed, average response time `23ms`).
- **OpenAPI validation:** Passed (`spectacular --validate --fail-on-warn`, exit code `0`).
- **Security & static checks:** `manage.py check --deploy` passed (`0` issues), `pip-audit -r requirements.txt` reported `No known vulnerabilities found`, `ruff check .` and `ruff format --check .` passed.

---

## Deployment (Render Web Service + Render PostgreSQL 19)

The project is configured via [`render.yaml`](render.yaml) to deploy as a **Render Free Docker Web Service** in **Singapore** connected to an existing **Render PostgreSQL 19** database (`vehicle-system-db`, database `vehicle_system_db`, region `Singapore`, plan `Free`).

> **Free-tier limitation:** Render Free PostgreSQL databases expire **30 days** after creation (with a 14-day grace period before deletion), and free Render web services sleep after 15 minutes of inactivity.

1. In the Render dashboard, open your existing **`vehicle-system-db`** PostgreSQL instance and copy its **Internal Database URL** (never commit or hardcode this value).
2. In Render, choose **New + -> Blueprint** and select `https://github.com/lamees-jaleel/vehicle_system` (`render.yaml` is detected automatically; it does not create another database).
3. Paste the Internal Database URL into **`DATABASE_URL`** when prompted.
4. `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` are configured automatically from Render's **`RENDER_EXTERNAL_HOSTNAME`** environment variable. You can still set `DJANGO_ALLOWED_HOSTS` or `DJANGO_CSRF_TRUSTED_ORIGINS` explicitly in the dashboard to add custom domains.
5. Deploy. Because Render's free tier does not support `preDeployCommand`, the startup command runs `python manage.py migrate --noinput` before launching Gunicorn (`2` workers, WhiteNoise enabled) and verifies `/health/`.

---

## Security Note

Per the assignment requirements, API endpoints are intentionally accessible without authentication so reviewers can test directly in Swagger UI and Postman. For multi-user production use, add authentication/authorization (such as JWT/token auth with staff-only vehicle write permissions) and mask `customer_phone` in public list responses.

---

## Live API & Demonstration Video

- **Live API:** https://vehicle-inventory-api-ija7.onrender.com/api/
- **Swagger UI:** https://vehicle-inventory-api-ija7.onrender.com/api/docs/
- **ReDoc:** https://vehicle-inventory-api-ija7.onrender.com/api/redoc/
- **Health Check:** https://vehicle-inventory-api-ija7.onrender.com/health/
- **Demo Video (2–5 min):** `TBD — add YouTube or Google Drive link after recording`

---

## Author

**Lamees Jaleel**
