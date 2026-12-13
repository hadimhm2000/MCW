"""Every periodic job that operations rely on is really scheduled, and names a task that exists."""

from __future__ import annotations

from django.conf import settings

from karghahyar.celery import app

REQUIRED = {
    "core.tasks.heartbeat",  # /health reports "no_heartbeat" without it
    "core.tasks.watch_health",
    "core.tasks.nightly_backup",
    "core.tasks.verify_audit_chain",
    "core.tasks.restore_test",
}


def test_operations_jobs_are_scheduled() -> None:
    tasks = {entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()}
    assert REQUIRED.issubset(tasks)


def test_every_scheduled_task_is_registered() -> None:
    app.loader.import_default_modules()
    for entry in settings.CELERY_BEAT_SCHEDULE.values():
        assert entry["task"] in app.tasks, entry["task"]
