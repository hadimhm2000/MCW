"""WebSocket authentication with the same login session cookie as the web pages."""

from __future__ import annotations

from http.cookies import SimpleCookie
from types import SimpleNamespace
from typing import Any

from channels.db import database_sync_to_async

from core.rls import rls_context


def _cookies(scope: dict[str, Any]) -> dict[str, str]:
    raw = b""
    for name, value in scope.get("headers", []):
        if name == b"cookie":
            raw = value
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw.decode("latin-1"))
    except Exception:  # a malformed cookie header means "not logged in"
        return {}
    return {k: v.value for k, v in jar.items()}


def person_from_scope(scope: dict[str, Any]) -> Any:
    from identity.sessions import resolve_request_person

    with rls_context(None):
        person, _session = resolve_request_person(SimpleNamespace(COOKIES=_cookies(scope)))  # type: ignore[arg-type]
    return person


class SessionPersonMiddleware:
    """Puts `scope["person"]` (or None) for the consumer. The consumer refuses anonymous sockets."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> Any:
        scope = dict(scope)
        scope["person"] = await database_sync_to_async(person_from_scope)(scope)
        return await self.inner(scope, receive, send)
