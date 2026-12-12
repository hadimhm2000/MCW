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
DEVICE_COOKIE = "kh_device"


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


def device_label_from(user_agent: str) -> str:
    ua = user_agent.lower()
    os_name = (
        "Android"
        if "android" in ua
        else "iPhone"
        if "iphone" in ua
        else "iPad"
        if "ipad" in ua
        else "Windows"
        if "windows" in ua
        else "Mac"
        if "mac os" in ua
        else "Linux"
        if "linux" in ua
        else "نامشخص"
    )
    browser = (
        "Edge"
        if "edg/" in ua
        else "Chrome"
        if "chrome" in ua
        else "Firefox"
        if "firefox" in ua
        else "Safari"
        if "safari" in ua
        else ""
    )
    return f"{os_name} {browser}".strip()


def start_session(
    request: HttpRequest, person: Person, *, is_kiosk: bool = False, trusted_days: int = 0
) -> LoginSession:
    """Create a session row and schedule the cookie. Callers handle MFA and notices first."""
    key = new_session_key()
    ua = request.headers.get("User-Agent", "")[:500]
    now = timezone.now()
    session = LoginSession.objects.create(
        person=person,
        key_hash=hash_key(key),
        device_label=device_label_from(ua),
        device_id=hash_key(request.COOKIES.get(DEVICE_COOKIE, ""))
        if request.COOKIES.get(DEVICE_COOKIE)
        else "",
        user_agent=ua,
        ip=request.META.get("REMOTE_ADDR"),
        started_at=now,
        last_seen_at=now,
        trusted_until=now + timedelta(days=trusted_days) if trusted_days else None,
        is_kiosk=is_kiosk,
    )
    request._kh_new_session_key = key  # type: ignore[attr-defined]
    request.person = person  # type: ignore[attr-defined]
    request.login_session = session  # type: ignore[attr-defined]
    return session


def end_session(request: HttpRequest, reason: str = "logout") -> None:
    session = getattr(request, "login_session", None)
    if session is not None:
        LoginSession.objects.filter(pk=session.pk, ended_at__isnull=True).update(
            ended_at=timezone.now(), end_reason=reason
        )
    request._kh_clear_session = True  # type: ignore[attr-defined]


def after_response(request: HttpRequest, response: HttpResponse) -> None:
    """Hook for cookie maintenance (set or clear the session cookie)."""
    new_key = getattr(request, "_kh_new_session_key", None)
    if new_key:
        response.set_cookie(
            SESSION_COOKIE, new_key, httponly=True, samesite="Lax", secure=request.is_secure()
        )
    if getattr(request, "_kh_clear_session", False):
        response.delete_cookie(SESSION_COOKIE)
