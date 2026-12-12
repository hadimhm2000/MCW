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


# --- step 3.12: audit chain, backups, health -----------------------------------------------------


def holders(permission: str) -> list[int]:
    """Active people who hold a permission (the admin for backups and audit)."""
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute(
            "SELECT id FROM persons WHERE deleted_at IS NULL AND status = 'active' AND kh_has_perm(id, %s)",
            [permission],
        )
        return [row[0] for row in cur.fetchall()]


def _alert(permission: str, kind: str, action: str, after: dict[str, object]) -> None:
    from core.activity import log_event
    from core.notifications import notify_many

    with transaction.atomic():
        log_event(action, after=after)
        notify_many(holders(permission), kind)


@shared_task
def verify_audit_chain() -> bool:
    """Nightly: recompute the hash chain of activity_events; alert the auditors on any mismatch."""
    from core.activity import verify_chain

    result = verify_chain()
    if result.ok:
        logger.info("Audit chain verified: %s events", result.checked)
        from core.activity import log_event

        with transaction.atomic():
            log_event("audit.chain_verified", after={"checked": result.checked})
        return True
    logger.error("Audit chain broken at event %s: %s", result.broken_at, result.reason)
    _alert(
        "audit.view",
        "system.audit_broken",
        "audit.chain_broken",
        {"broken_at": result.broken_at, "reason": result.reason, "checked": result.checked},
    )
    return False


@shared_task
def nightly_backup() -> str:
    from core.backup import run_backup

    try:
        path = run_backup()
    except Exception as exc:
        logger.error("Backup failed: %s", type(exc).__name__)
        _alert("backup.manage", "system.backup_failed", "backup.failed", {"error": type(exc).__name__})
        return ""
    from core.activity import log_event

    with transaction.atomic():
        log_event("backup.created", after={"file": path.name, "bytes": path.stat().st_size})
    return path.name


@shared_task
def restore_test() -> bool:
    from core.backup import restore_test as run

    report = run()
    if not report.ok:
        logger.error("Restore test failed for %s: %s", report.backup, report.error)
        _alert(
            "backup.manage",
            "system.backup_failed",
            "backup.restore_test_failed",
            {"backup": report.backup, "error": report.error[:200]},
        )
        return False
    from core.activity import log_event

    with transaction.atomic():
        log_event(
            "backup.restore_tested",
            after={"backup": report.backup, "checks": {k: list(v) for k, v in report.checks.items()}},
        )
    return True


@shared_task
def heartbeat() -> None:
    from core.health import beat

    beat()


HEALTH_ALERT_KEY = "kh:health-alerted"


@shared_task
def watch_health() -> list[str]:
    """Every 15 minutes: alert the admin once (per 6 hours) when a component is not ok."""
    from django.core.cache import cache

    from core.health import problems, report

    found = problems(report())
    if found and cache.add(HEALTH_ALERT_KEY, 1, timeout=6 * 3600):
        _alert("backup.manage", "system.health", "system.health_problem", {"problems": found})
    return found
