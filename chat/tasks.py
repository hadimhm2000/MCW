"""Celery tasks of the messenger (they run as the trusted system, see core.celery_base)."""

from celery import shared_task


@shared_task
def refresh_observers() -> int:
    """Hourly: follow org-tree changes so every channel's transparent supervisor stays correct."""
    from chat import services
    from chat.models import Channel

    n = 0
    for channel in Channel.objects.select_related("owner").filter(archived_at__isnull=True):
        services.refresh_observer(channel)
        n += 1
    return n
