"""WSGI config for vehicle_system project."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "vehicle_system.settings.local")

application = get_wsgi_application()
