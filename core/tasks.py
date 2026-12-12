"""Celery tasks of the core app."""

from celery import shared_task


@shared_task
def ping() -> str:
    """Smoke-test task: proves the worker can receive and run tasks."""
    return "pong"
