"""Celery tasks of the identity app."""

from __future__ import annotations

import logging

from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task
def sync_hr_sources(force: bool = False) -> int:
    """Hourly beat job: at the hour set in `hr.sync_hour`, sync every enabled HR API source.

    Runs as the trusted system (core.celery_base). Returns how many sources were synced.
    """
    from core.config import get_setting
    from identity.hr_api import HrApiError, sync_now
    from identity.models import HrApiSource

    if not force and timezone.localtime().hour != int(get_setting("hr.sync_hour")):
        return 0
    done = 0
    for source in HrApiSource.objects.filter(is_enabled=True):
        try:
            sync_now(actor=None, source=source)
            done += 1
        except HrApiError:
            logger.warning("HR sync failed for source id=%s", source.pk)
    return done
