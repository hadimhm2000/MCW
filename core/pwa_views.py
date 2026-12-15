"""PWA shell: manifest, service worker (served from the site root for scope "/"), offline page."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

from core.permissions import public, require_login

SW_PATH = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"


@public
@require_GET
@cache_control(max_age=3600)
def manifest(request: HttpRequest) -> JsonResponse:
    data = {
        "name": "MCW",
        "short_name": "MCW",
        "lang": "fa",
        "dir": "rtl",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#F8FAFC",
        "theme_color": "#1E3A5F",
        "icons": [
            {"src": static("icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {
                "src": static("icons/maskable-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    response = JsonResponse(data, json_dumps_params={"ensure_ascii": False})
    response["Content-Type"] = "application/manifest+json"
    return response


@public
@require_GET
@cache_control(no_cache=True)
def service_worker(request: HttpRequest) -> HttpResponse:
    response = HttpResponse(SW_PATH.read_text(encoding="utf-8"), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    return response


@require_login
@require_GET
def install(request: HttpRequest) -> HttpResponse:
    """«نصب برنامه روی گوشی»: steps for Android and iPhone, and the phone-notification switch."""
    from work.views import header_context

    person = request.person  # type: ignore[attr-defined]
    return render(request, "core/install.html", {"nav": "me", **header_context(person)})


@public
@require_GET
def offline(request: HttpRequest) -> HttpResponse:
    return render(request, "core/offline.html")


@public
@require_GET
def styleguide(request: HttpRequest) -> HttpResponse:
    """Every component, light and dark. Development only."""
    if not settings.STYLEGUIDE_ENABLED:
        raise Http404
    return render(
        request, "core/styleguide.html", {"demo_person": {"initials": "رم", "full_name": "رضا محمدی"}}
    )
