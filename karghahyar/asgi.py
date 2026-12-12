"""ASGI entry point (Daphne): HTTP pages and the messenger WebSocket (session-cookie auth)."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "karghahyar.settings.dev")

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

django_asgi_app = get_asgi_application()

from chat.routing import websocket_urlpatterns  # noqa: E402  (needs the app registry)
from chat.ws_auth import SessionPersonMiddleware  # noqa: E402

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(SessionPersonMiddleware(URLRouter(websocket_urlpatterns))),
    }
)
