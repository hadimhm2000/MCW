"""Celery tasks of the core app."""

from celery import shared_task


@shared_task
def ping() -> str:
    """Smoke-test task: proves the worker can receive and run tasks."""
    return "pong"


@shared_task
def purge_expired_files() -> int:
    """Daily retention job (runs as the system, see core.celery_base)."""
    from core.files import purge_expired

    return purge_expired()
