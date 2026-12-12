"""POST /api/offline/ — the single endpoint the offline queue syncs to."""

from __future__ import annotations

import json
import uuid

from django.http import HttpRequest, JsonResponse
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from core import offline
from core.permissions import require_login


@require_login
@require_POST
def sync(request: HttpRequest) -> JsonResponse:
    try:
        body = json.loads(request.body or b"{}")
        client_uuid = uuid.UUID(str(body["client_uuid"]))
        kind = str(body["kind"])
        payload = body.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"status": "rejected", "message": "داده نامعتبر است."}, status=400)
    client_at = parse_datetime(str(body.get("client_at") or "")) if body.get("client_at") else None
    result, duplicate = offline.apply(request.person, client_uuid, kind, payload, client_at)  # type: ignore[attr-defined]
    return JsonResponse({**result.as_dict(), "duplicate": duplicate})
