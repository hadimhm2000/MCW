"""Views of the core app."""

import logging

from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from core.permissions import public

logger = logging.getLogger(__name__)


@public
@require_GET
@never_cache
def health(request: HttpRequest) -> JsonResponse:
    """Liveness/readiness probe. Public by design: it reveals no data, only «ok» or a problem code
    per component. 200 when the database answers, 503 otherwise."""
    from core import health as checks

    result = checks.report()
    if result["database"] != "ok":
        logger.error("Health check: database unavailable")
        return JsonResponse({"status": "error", **result}, status=503)
    status = "ok" if not checks.problems(result) else "degraded"
    return JsonResponse({"status": status, **result})
