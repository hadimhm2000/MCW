"""ASGI entry point (Daphne). HTTP now; WebSocket routes are added in later phases."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "karghahyar.settings.dev")

from channels.routing import ProtocolTypeRouter, URLRouter
from django.core.asgi import get_asgi_application

django_asgi_app = get_asgi_application()

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": URLRouter([]),
    }
)
