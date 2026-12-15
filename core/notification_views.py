"""Bell page, notification preferences and Web Push subscriptions (section 13)."""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.activity import log_event
from core.models import Notification, NotificationLevel, NotificationPref, PushSubscription
from core.notifications import KINDS, bell_filter, url_for, work_filter
from core.permissions import require_login

PAGE_SIZE = 100

# Plain-language section shown under a notification's title, by kind prefix.
SECTIONS = {
    "login": "امنیت حساب",
    "system": "سامانه",
    "request": "درخواست‌ها",
    "task": "کارها",
    "followup": "پیگیری",
    "delay": "تأخیرها",
    "handover": "تحویل شیفت",
    "duty": "وظیفه‌ها",
    "colleague": "همکاران",
    "collab": "همکاری",
    "chat": "پیام‌ها",
    "announcement": "اطلاعیه‌ها",
    "form": "فرم‌ها",
    "letter": "نامه‌ها",
    "report": "گزارش‌ها",
}
GOOD_ENDINGS = ("approved", "done", "confirmed", "read", "excused", "closed", "seen")


def tone(note: Notification) -> str:
    """success / info / warning / error, always shown with an icon and a word, never colour alone."""
    if note.level == NotificationLevel.URGENT:
        return "error"
    if note.kind.rsplit(".", 1)[-1] in GOOD_ENDINGS:
        return "success"
    if note.level == NotificationLevel.IMPORTANT:
        return "warning"
    return "info"


@require_login
@require_GET
def bell(request: HttpRequest) -> HttpResponse:
    from work.views import header_context

    person = request.person  # type: ignore[attr-defined]
    rows = decorate(
        list(Notification.objects.filter(bell_filter(), person=person).order_by("-created_at")[:PAGE_SIZE])
    )
    fresh = [r for r in rows if r.read_at is None]
    seen = [r for r in rows if r.read_at is not None]
    return render(
        request, "core/notifications.html", {"fresh": fresh, "seen": seen, **header_context(person)}
    )


@require_login
@require_POST
def open_notification(request: HttpRequest, note_id: int) -> HttpResponse:
    note = get_object_or_404(Notification, pk=note_id, person=request.person)  # type: ignore[attr-defined]
    if note.read_at is None:
        Notification.objects.filter(pk=note.pk).update(read_at=timezone.now())
    return redirect(url_for(note))


@require_login
@require_POST
def dismiss_notification(request: HttpRequest, note_id: int) -> HttpResponse:
    """The X on a notification card: mark it read (never deleted). HTMX removes the card."""
    Notification.objects.filter(
        pk=note_id,
        person=request.person,  # type: ignore[attr-defined]
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    if request.headers.get("HX-Request"):
        return HttpResponse("")
    return redirect("notifications")


@require_login
@require_POST
def read_all(request: HttpRequest) -> HttpResponse:
    """«همه خوانده شد»: under the bell, or (scope=work) the new items on the «کارها» page."""
    work = request.POST.get("scope") == "work"
    Notification.objects.filter(
        work_filter() if work else bell_filter(),
        person=request.person,  # type: ignore[attr-defined]
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    return redirect("dashboard" if work else "notifications")


def decorate(rows: list[Notification]) -> list[Notification]:
    for row in rows:
        row.link = url_for(row)  # type: ignore[attr-defined]
        row.tone = tone(row)  # type: ignore[attr-defined]
        row.section = SECTIONS.get(row.kind.split(".", 1)[0], "")  # type: ignore[attr-defined]
    return rows


def fresh_work(person: Any, limit: int = 30) -> list[Notification]:
    """Unread work notifications, shown at the top of the «کارها» page."""
    return decorate(
        list(
            Notification.objects.filter(work_filter(), person=person, read_at__isnull=True).order_by(
                "-created_at"
            )[:limit]
        )
    )


def _mutable_kinds() -> list[tuple[str, str]]:
    """Urgent kinds can never be muted (section 13)."""
    return [(code, k.title) for code, k in KINDS.items() if k.level != NotificationLevel.URGENT]


@require_login
def preferences(request: HttpRequest) -> HttpResponse:
    from work.views import header_context

    person = request.person  # type: ignore[attr-defined]
    kinds = _mutable_kinds()
    prefs = {p.kind: p for p in NotificationPref.objects.filter(person=person)}
    if request.method == "POST":
        muted = set(request.POST.getlist("muted"))
        quiet = set(request.POST.getlist("quiet"))
        changes = {}
        with transaction.atomic():
            for code, _title in kinds:
                want = (code in muted, code in quiet)
                pref = prefs.get(code)
                have = (pref.muted, pref.quiet_outside_shift) if pref else (False, False)
                if want == have:
                    continue
                NotificationPref.objects.update_or_create(
                    person=person, kind=code, defaults={"muted": want[0], "quiet_outside_shift": want[1]}
                )
                changes[code] = {"muted": want[0], "quiet": want[1]}
            if changes:
                log_event("notification.prefs_changed", actor=person, obj=person, after=changes)
        return redirect("notification_prefs")
    rows = [
        {
            "code": code,
            "title": title,
            "muted": bool(prefs.get(code) and prefs[code].muted),
            "quiet": bool(prefs.get(code) and prefs[code].quiet_outside_shift),
        }
        for code, title in kinds
    ]
    return render(request, "core/notification_prefs.html", {"rows": rows, **header_context(person)})


@require_login
@require_GET
def push_key(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"key": settings.VAPID_PUBLIC_KEY if settings.VAPID_PRIVATE_KEY else ""})


@require_login
@require_POST
def push_subscribe(request: HttpRequest) -> JsonResponse:
    person = request.person  # type: ignore[attr-defined]
    try:
        data = json.loads(request.body or b"{}")
        endpoint = str(data["endpoint"])
        keys = data["keys"]
        p256dh, auth = str(keys["p256dh"]), str(keys["auth"])
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
    if not endpoint.startswith("https://") or len(endpoint) > 1000 or len(p256dh) > 200 or len(auth) > 100:
        return JsonResponse({"ok": False}, status=400)
    from core.rls import system_context

    with system_context(), transaction.atomic():
        # an endpoint belongs to one browser: if someone else used it before, it moves to this person
        sub, created = PushSubscription.objects.update_or_create(
            endpoint=endpoint, defaults={"person": person, "p256dh": p256dh, "auth": auth, "is_active": True}
        )
        if created:
            log_event("push.subscribed", actor=person, obj=sub)
    return JsonResponse({"ok": True})


@require_login
@require_POST
def push_unsubscribe(request: HttpRequest) -> JsonResponse:
    person = request.person  # type: ignore[attr-defined]
    try:
        endpoint = str(json.loads(request.body or b"{}")["endpoint"])
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
    with transaction.atomic():
        count = PushSubscription.objects.filter(person=person, endpoint=endpoint, is_active=True).update(
            is_active=False, updated_at=timezone.now()
        )
        if count:
            log_event("push.unsubscribed", actor=person, obj=person)
    return JsonResponse({"ok": True})
