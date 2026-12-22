#!/bin/sh
set -e

python manage.py migrate --noinput

exec gunicorn vehicle_system.wsgi:application \
  --bind "0.0.0.0:${PORT:-10000}" \
  --workers "${GUNICORN_WORKERS:-2}" \
  --no-control-socket
