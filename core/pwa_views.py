"""PWA shell: manifest, service worker (served from the site root for scope "/"), offline page."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

from core.permissions import public

SW_PATH = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"


@public
@require_GET
@cache_control(max_age=3600)
def manifest(request: HttpRequest) -> JsonResponse:
    data = {
        "name": "کارگاه‌یار",
        "short_name": "کارگاه‌یار",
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


# (permission or None, url name, icon, label). Shown only if the person may use it.
HOME_LINKS: tuple[tuple[str | None, str, str, str], ...] = (
    ("org.view", "org_tree", "tree", "درخت سازمانی"),
    ("people.view", "people_search", "search", "جستجوی همکاران"),
    (None, "profile_me", "user", "پروفایل من"),
    (None, "my_duties", "tasks", "وظایف من"),
    (None, "todo_list", "check", "کارهای من (یادداشت شخصی)"),
    (None, "colleagues", "users", "همکاران من"),
    ("duty.assign", "team_duties", "users", "وظایف زیرمجموعه"),
    (None, "notifications", "bell", "اعلان‌ها"),
    ("message.send", "chat_home", "chat", "پیام‌ها"),
    (None, "announcements", "megaphone", "اعلان عمومی"),
    (None, "collab_list", "users", "کار مشترک"),
    (None, "my_forms", "file-text", "فرم‌های من"),
    (None, "letters_inbox", "mail", "نامه‌ها"),
    (None, "archive", "search", "بایگانی فرم‌ها"),
    (None, "reports_index", "file-text", "گزارش‌ها"),
    (None, "my_history", "clock", "سابقه من"),
    ("shift.handover", "my_handover", "repeat", "تحویل شیفت من"),
    ("shift.handover", "handover_received", "repeat", "تحویل دریافتی"),
    ("shift.handover.approve", "handover_review", "check", "بازبینی تحویل شیفت"),
    (None, "my_delays", "clock", "سابقه تأخیرهای من"),
    ("settings.manage", "shift_admin", "calendar", "شیفت‌ها"),
    (None, "security_settings", "lock", "تنظیمات امنیتی من"),
    ("settings.manage", "factory_settings", "settings", "تنظیمات کارخانه"),
    ("settings.manage", "request_types", "file-text", "انواع درخواست"),
    ("forms.build", "form_admin_list", "file-text", "کتابخانه فرم"),
    ("letterhead.manage", "letterhead_list", "file-text", "سربرگ‌ها"),
    ("org.edit", "home_buttons", "home", "دکمه‌های صفحه اصلی"),
    ("people.import", "people_import", "upload", "ورود افراد"),
    ("people.manage", "activation_links", "users", "لینک‌های فعال‌سازی"),
    ("bulk.assign", "bulk_assign", "tasks", "تخصیص گروهی"),
)
