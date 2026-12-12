"""WSGI entry point (used only by tools that need WSGI; production runs ASGI)."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "karghahyar.settings.dev")

application = get_wsgi_application()
