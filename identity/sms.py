"""SMS gateway interface. The text of a message is never stored or logged (only `sms_log` metadata).

To plug in an Iranian provider, implement `SmsProvider.send` in a new class and set
SMS_PROVIDER=<dotted.path.ToTheClass> in the environment.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

from core.models import SmsLog

logger = logging.getLogger(__name__)


class SmsSendError(RuntimeError):
    """Temporary failure: the task retries with backoff."""


class SmsProvider(Protocol):
    def send(self, phone: str, text: str) -> str:
        """Send one message and return the provider's reference. Raise SmsSendError to retry."""
        ...


@dataclass
class SentMessage:
    phone: str
    text: str


class MockSmsProvider:
    """Development/test provider: keeps messages in memory (OUTBOX) instead of sending them."""

    OUTBOX: list[SentMessage] = []
    fail_next = 0

    def send(self, phone: str, text: str) -> str:
        if MockSmsProvider.fail_next > 0:
            MockSmsProvider.fail_next -= 1
            raise SmsSendError("mock failure")
        MockSmsProvider.OUTBOX.append(SentMessage(phone, text))
        return f"mock-{len(MockSmsProvider.OUTBOX)}"


@lru_cache(maxsize=1)
def provider() -> SmsProvider:
    cls = import_string(settings.SMS_PROVIDER)
    return cls()  # type: ignore[no-any-return]


def queue_sms(*, person_id: int | None, phone: str, kind: str, text: str) -> SmsLog:
    """Record the SMS and send it through Celery once the current transaction commits."""
    log = SmsLog.objects.create(person_id=person_id, kind=kind, status="queued")
    if not phone:
        SmsLog.objects.filter(pk=log.pk).update(status="no_phone")
        return log
    from identity.tasks import send_sms

    transaction.on_commit(lambda: send_sms.delay(log.pk, phone, text))
    return log
