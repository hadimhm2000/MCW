"""Delivery of notifications outside the app (section 13).

- In-app: the row in `notifications` (always; the bell page).
- Web Push: through a `PushProvider` (VAPID by default; behind an interface so it can be swapped).
- SMS: only for urgent events, through the phase 1 `SmsProvider` (identity.sms.queue_sms).

Rules:
- The text is the fixed catalogue title plus a link. Nothing else is ever sent (no content, no personal data).
- Outside the person's shift it is quiet (in-app only), unless the notification is urgent.
- A person can mute a non-urgent kind, or ask for quiet outside shift for it. Urgent ones cannot be muted.
- Sending runs in Celery with retry; dead push endpoints are switched off.
"""

from __future__ import annotations

import importlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from django.conf import settings
from django.utils import timezone
from django.utils.module_loading import import_string

from core.models import Notification, NotificationLevel, NotificationPref, PushSubscription

logger = logging.getLogger(__name__)


# --- push providers ------------------------------------------------------------------------------


class PushError(RuntimeError):
    """A temporary failure: retry later."""


class PushGoneError(RuntimeError):
    """The endpoint no longer exists (HTTP 404/410): switch the subscription off."""


class PushProvider(Protocol):
    def send(self, subscription: PushSubscription, payload: dict[str, Any], *, urgent: bool) -> None: ...


@dataclass
class SentPush:
    endpoint: str
    payload: dict[str, Any]
    urgent: bool


class MockPushProvider:
    """Development/test provider: keeps pushes in memory."""

    OUTBOX: list[SentPush] = []
    fail_next = 0
    gone: set[str] = set()

    def send(self, subscription: PushSubscription, payload: dict[str, Any], *, urgent: bool) -> None:
        if subscription.endpoint in MockPushProvider.gone:
            raise PushGoneError("gone")
        if MockPushProvider.fail_next > 0:
            MockPushProvider.fail_next -= 1
            raise PushError("mock failure")
        MockPushProvider.OUTBOX.append(SentPush(subscription.endpoint, payload, urgent))


class WebPushProvider:
    """Standard Web Push with VAPID keys (pywebpush). Does nothing while no private key is configured."""

    def send(self, subscription: PushSubscription, payload: dict[str, Any], *, urgent: bool) -> None:
        if not settings.VAPID_PRIVATE_KEY:
            return
        webpush_mod = importlib.import_module("pywebpush")
        session = None
        if settings.PUSH_PROXY:  # e.g. a small proxy outside the country when push services refuse the server
            import requests

            session = requests.Session()
            session.proxies = {"https": settings.PUSH_PROXY, "http": settings.PUSH_PROXY}
        try:
            webpush_mod.webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": settings.VAPID_SUBJECT},
                ttl=3600 if urgent else 86400,
                headers={"Urgency": "high" if urgent else "normal"},
                timeout=15,
                requests_session=session,
            )
        except webpush_mod.WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                raise PushGoneError(str(status)) from None
            raise PushError(str(status or "error")) from None


@lru_cache(maxsize=1)
def push_provider() -> PushProvider:
    cls = import_string(settings.PUSH_PROVIDER)
    return cls()  # type: ignore[no-any-return]


# --- decision ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    push: bool
    sms: bool
    reason: str


def decide(note: Notification, now: datetime | None = None) -> Decision:
    """What to send outside the app for this notification."""
    from core.config import get_setting
    from shift.schedule import is_on_shift

    urgent = note.level == NotificationLevel.URGENT
    if urgent:
        return Decision(push=True, sms=True, reason="urgent")
    if note.level == NotificationLevel.INFO:
        return Decision(push=False, sms=False, reason="info")  # collected into the daily summary
    pref = NotificationPref.objects.filter(person_id=note.person_id, kind=note.kind).first()
    if pref is not None and pref.muted:
        return Decision(push=False, sms=False, reason="muted")
    quiet = bool(get_setting("notify.quiet_outside_shift")) or (pref is not None and pref.quiet_outside_shift)
    if quiet and not is_on_shift(note.person, now):
        return Decision(push=False, sms=False, reason="quiet")
    return Decision(push=True, sms=False, reason="normal")


def payload_for(note: Notification) -> dict[str, Any]:
    """The only data that leaves the server: the fixed title and a link."""
    from core.notifications import url_for

    return {
        "title": "MCW",
        "body": note.title,
        "url": url_for(note),
        "tag": f"kh-{note.pk}",
        "silent": note.level == NotificationLevel.NORMAL,
    }


def sms_text(note: Notification) -> str:
    from core.notifications import url_for

    base = (settings.SITE_URL or "").rstrip("/")
    return f"MCW: {note.title}\n{base}{url_for(note)}"


# --- sending -------------------------------------------------------------------------------------


def schedule_delivery(notification_id: int) -> None:
    """Called after the transaction that created the notification commits."""
    from core.tasks import deliver_notification

    deliver_notification.delay(notification_id)


def push_to_person(note: Notification, only: list[int] | None = None) -> list[int]:
    """Send to the person's active subscriptions (or only to `only`). Returns the ids that failed
    temporarily, so a retry does not send twice to the devices that already got it."""
    failed: list[int] = []
    payload = payload_for(note)
    urgent = note.level == NotificationLevel.URGENT
    subs = PushSubscription.objects.filter(person_id=note.person_id, is_active=True)
    if only is not None:
        subs = subs.filter(pk__in=only)
    for sub in subs:
        try:
            push_provider().send(sub, payload, urgent=urgent)
        except PushGoneError:
            PushSubscription.objects.filter(pk=sub.pk).update(is_active=False, updated_at=timezone.now())
        except PushError:
            PushSubscription.objects.filter(pk=sub.pk).update(failures=sub.failures + 1)
            failed.append(sub.pk)
    return failed


def send_urgent_sms(note: Notification) -> None:
    from core.models import SmsKind
    from identity.sms import queue_sms

    queue_sms(person_id=note.person_id, phone=note.person.phone, kind=SmsKind.URGENT, text=sms_text(note))
