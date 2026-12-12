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


@shared_task
def expire_media() -> int:
    """Nightly retention (map 9.3): remove expired chat media; the message text stays."""
    from django.utils import timezone

    from chat.models import MessageFile
    from core.files import purge_expired

    purge_expired()
    return MessageFile.objects.filter(file__deleted_at__isnull=False, expired_at__isnull=True).update(
        expired_at=timezone.now()
    )


@shared_task
def announcement_reminders() -> int:
    """Hourly: remind people who have not pressed «خواندم» yet (map 9.2)."""
    from chat.announcements import send_reminders

    return send_reminders()
