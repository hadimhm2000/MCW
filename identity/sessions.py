"""Login sessions (table `sessions`): create, resolve, idle timeout, end. Expanded in step 1.11."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import TYPE_CHECKING

from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from core.config import get_int
from core.rls import system_context
from identity.models import LoginSession, Person

if TYPE_CHECKING:
    pass

SESSION_COOKIE = "kh_session"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def new_session_key() -> str:
    return secrets.token_urlsafe(32)


def resolve_request_person(request: HttpRequest) -> tuple[Person | None, LoginSession | None]:
    key = request.COOKIES.get(SESSION_COOKIE)
    if not key:
        return None, None
    with system_context():
        session = (
            LoginSession.objects.select_related("person")
            .filter(key_hash=hash_key(key), ended_at__isnull=True)
            .first()
        )
        if session is None:
            return None, None
        now = timezone.now()
        idle = get_int("kiosk.idle_seconds") if session.is_kiosk else get_int("session.idle_minutes") * 60
        if now - session.last_seen_at > timedelta(seconds=idle):
            session.ended_at = now
            session.end_reason = "idle"
            session.save(update_fields=["ended_at", "end_reason"])
            return None, None
        person = session.person
        if not person.is_active or (
            getattr(person, "credential", None) and person.credential.locked_by_owner_at
        ):
            return None, None
        if now - session.last_seen_at > timedelta(seconds=60):
            LoginSession.objects.filter(pk=session.pk).update(last_seen_at=now)
    return person, session


def after_response(request: HttpRequest, response: HttpResponse) -> None:
    """Hook for cookie maintenance (set or clear the session cookie)."""
    new_key = getattr(request, "_kh_new_session_key", None)
    if new_key:
        response.set_cookie(
            SESSION_COOKIE, new_key, httponly=True, samesite="Lax", secure=request.is_secure()
        )
    if getattr(request, "_kh_clear_session", False):
        response.delete_cookie(SESSION_COOKIE)
