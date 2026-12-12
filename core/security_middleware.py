"""Security headers and a write rate limit (step 3.12).

CSP note: Alpine.js (standard build) evaluates expressions and the templates carry small inline
scripts, so script-src keeps 'unsafe-inline' and 'unsafe-eval'. Everything else is locked to
'self' (plus the storage origin for signed file URLs, CSP_EXTRA_SOURCES).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from core.config import get_int

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
RATE_EXEMPT = frozenset({"/health"})


def content_security_policy() -> str:
    extra = " ".join(getattr(settings, "CSP_EXTRA_SOURCES", []))
    files = f"'self' data: blob: {extra}".strip()
    return "; ".join(
        (
            "default-src 'self'",
            "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
            "style-src 'self' 'unsafe-inline'",
            f"img-src {files}",
            f"media-src {files}",
            "font-src 'self' data:",
            f"connect-src 'self' ws: wss: {extra}".strip(),
            "worker-src 'self'",
            "manifest-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


class SecurityHeadersMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.csp = content_security_policy()

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", self.csp)
        response.setdefault(
            "Permissions-Policy", "camera=(self), microphone=(self), geolocation=(), payment=()"
        )
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        return response


def client_ip(request: HttpRequest) -> str:
    if getattr(settings, "USE_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return str(forwarded).split(",")[0].strip()
    return str(request.META.get("REMOTE_ADDR", ""))


class WriteRateLimitMiddleware:
    """Fixed one-minute window on writes, per signed-in person (or per IP when signed out).
    The limit is the setting security.write_rate_per_minute. Login has its own stricter limit."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        enabled = getattr(settings, "WRITE_RATE_LIMIT_ENABLED", True)
        if enabled and request.method in WRITE_METHODS and request.path not in RATE_EXEMPT:
            person = getattr(request, "person", None)
            who = f"p{person.pk}" if person is not None else f"ip{client_ip(request)}"
            key = f"kh:wrl:{who}:{int(time.time() // 60)}"
            try:
                cache.add(key, 0, timeout=120)
                count = int(cache.incr(key))
            except Exception:
                count = 0  # the cache being down must not stop the factory
            if count > get_int("security.write_rate_per_minute"):
                response = HttpResponse("درخواست‌ها زیاد است؛ یک دقیقه دیگر دوباره تلاش کنید.", status=429)
                response["Retry-After"] = "60"
                response["Content-Type"] = "text/plain; charset=utf-8"
                return response
        return self.get_response(request)
