"""Views of the core app."""

import logging

from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from core.permissions import public

logger = logging.getLogger(__name__)


@public
@require_GET
@never_cache
def health(request: HttpRequest) -> JsonResponse:
    """Liveness/readiness probe. Public by design: it reveals no data.

    Returns 200 when the database answers, 503 otherwise.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        logger.exception("Health check: database unavailable")
        return JsonResponse({"status": "error", "database": "down"}, status=503)
    return JsonResponse({"status": "ok", "database": "up"})
