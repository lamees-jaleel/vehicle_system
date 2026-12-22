# Production-oriented image for vehicle_system (Python 3.15.3)
FROM python:3.15.3-slim

# Prevent Python from writing .pyc files and enable unbuffered logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    GUNICORN_WORKERS=3

WORKDIR /app

# Create a non-root user for security
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

# Install runtime dependencies first for better Docker layer caching
COPY requirements.txt .
RUN pip install -r requirements.txt

# Copy project source code
COPY --chown=appuser:appgroup . .
RUN chmod 755 /app/start-render.sh

# Collect static assets (Django Admin, DRF) using ephemeral build-only values
RUN DJANGO_SETTINGS_MODULE=vehicle_system.settings.production \
    DJANGO_SECRET_KEY=build-only-placeholder-secret-key-0123456789abcdef \
    DJANGO_ALLOWED_HOSTS=localhost \
    DATABASE_URL=postgres://build:build@localhost:5432/build \
    python manage.py collectstatic --noinput \
    && chown -R appuser:appgroup /app/staticfiles

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health/', timeout=3)" || exit 1

CMD ["sh", "-c", "exec gunicorn vehicle_system.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${GUNICORN_WORKERS:-3} --no-control-socket"]
