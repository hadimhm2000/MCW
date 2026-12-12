"""Celery jobs of the reports app."""

from __future__ import annotations

from celery import shared_task

from reports import schedules


@shared_task
def send_scheduled_reports() -> int:
    return schedules.send_due()
