"""Celery tasks of the shift app."""

from __future__ import annotations

from celery import shared_task


@shared_task
def run_escalations() -> dict[str, int]:
    """Every minute: reminders, supervisor alerts, next-upstream escalation and delay records."""
    from dataclasses import asdict

    from shift.escalation import run
    from shift.handover import ensure_open

    ensure_open()  # open the handover of every running shift (and mark overdue ones late)
    return asdict(run())
