"""Celery tasks of the shift app."""

from __future__ import annotations

from celery import shared_task


@shared_task
def run_escalations() -> dict[str, int]:
    """Every minute: reminders, supervisor alerts, next-upstream escalation and delay records."""
    from dataclasses import asdict

    from shift.escalation import run

    return asdict(run())
