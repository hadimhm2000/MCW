"""Celery tasks of the identity app."""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task
from django.db.models import F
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


@shared_task(bind=True, max_retries=5)
def send_sms(self: Any, sms_log_id: int, phone: str, text: str) -> str:
    """Send one SMS with retry and exponential backoff. Never logs the phone number or the text."""
    from core.models import SmsLog
    from identity.sms import SmsSendError, provider

    SmsLog.objects.filter(pk=sms_log_id).update(attempts=F("attempts") + 1)
    try:
        ref = provider().send(phone, text)
    except SmsSendError as exc:
        if self.request.retries >= self.max_retries:
            SmsLog.objects.filter(pk=sms_log_id).update(status="failed")
            logger.warning("SMS id=%s failed permanently", sms_log_id)
            return "failed"
        SmsLog.objects.filter(pk=sms_log_id).update(status="retrying")
        raise self.retry(exc=exc, countdown=min(600, 10 * 2**self.request.retries)) from None
    SmsLog.objects.filter(pk=sms_log_id).update(status="sent", provider_ref=ref[:100], sent_at=timezone.now())
    return "sent"
