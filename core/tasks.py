"""Celery tasks of the core app."""

import logging

from celery import shared_task
from django.db import transaction

logger = logging.getLogger(__name__)


@shared_task
def ping() -> str:
    """Smoke-test task: proves the worker can receive and run tasks."""
    return "pong"


@shared_task
def purge_expired_files() -> int:
    """Daily retention job (runs as the system, see core.celery_base)."""
    from core.files import purge_expired

    return purge_expired()


PUSH_MAX_ATTEMPTS = 6


@shared_task
def deliver_notification(notification_id: int, only: list[int] | None = None, attempt: int = 1) -> str:
    """Push (and SMS for urgent) one notification. Failed devices are retried with backoff by a new
    task (not by raising), so the SMS and the bookkeeping of this run are kept. Logs ids only."""
    from django.utils import timezone

    from core.delivery import decide, push_to_person, send_urgent_sms
    from core.models import Notification

    note = Notification.objects.select_related("person", "person__shift").filter(pk=notification_id).first()
    if note is None:
        return "missing"
    if only is None:
        decision = decide(note)
        if not decision.push:
            return decision.reason
        if decision.sms:
            send_urgent_sms(note)
    failed = push_to_person(note, only)
    if failed:
        if attempt >= PUSH_MAX_ATTEMPTS:
            logger.warning("Push for notification id=%s failed permanently", notification_id)
            return "failed"
        countdown = min(600, 10 * 2**attempt)
        transaction.on_commit(
            lambda: deliver_notification.apply_async(
                args=(notification_id, failed, attempt + 1), countdown=countdown
            )
        )
        return "retrying"
    Notification.objects.filter(pk=note.pk, push_sent_at__isnull=True).update(push_sent_at=timezone.now())
    return "sent"
