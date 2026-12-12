"""Scheduled reports (report_schedules): weekly or monthly, delivered as a notification (with a
link that opens the live report under the owner's own visibility) or by e-mail (Excel file).

Rights are checked again at every sending: a schedule of someone who lost the right is skipped.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.models import ReportSchedule
from core.notifications import notify
from core.rls import rls_context, system_context
from reports import base

if TYPE_CHECKING:
    from identity.models import Person

FREQUENCIES = (("weekly", "هفتگی"), ("monthly", "ماهانه"))
DELIVERIES = (("notify", "اعلان"), ("email", "ایمیل"))
FILTER_KEYS = ("unit", "person", "kind")


def create(
    person: Person, report_key: str, frequency: str, delivery: str, data: Any, email: str = ""
) -> ReportSchedule:
    report = base.get(person, report_key)
    if report is None:
        raise base.ReportError("شما به این گزارش دسترسی ندارید.")
    if frequency not in dict(FREQUENCIES) or delivery not in dict(DELIVERIES):
        raise base.ReportError("زمان‌بندی نامعتبر است.")
    base.Filters.parse(data)  # validates the ids
    stored = {k: str(data.get(k, "")) for k in FILTER_KEYS if data.get(k)}
    if delivery == "email":
        try:
            validate_email(email)
        except Exception:
            raise base.ReportError("نشانی ایمیل درست نیست.") from None
        stored["email"] = email
    with transaction.atomic(), system_context():
        row = ReportSchedule.objects.create(
            owner=person, report_key=report_key, filter=stored, frequency=frequency, delivery=delivery
        )
        log_event(
            "report.schedule.created",
            actor=person,
            obj=row,
            after={"report": report_key, "frequency": frequency},
        )
    return row


def mine(person: Person) -> list[ReportSchedule]:
    with system_context():
        return list(ReportSchedule.objects.filter(owner=person, active=True).order_by("-created_at"))


def stop(person: Person, schedule_id: int) -> None:
    with transaction.atomic(), system_context():
        row = (
            ReportSchedule.objects.select_for_update()
            .filter(pk=schedule_id, owner=person, active=True)
            .first()
        )
        if row is None:
            raise base.ReportError("این زمان‌بندی پیدا نشد.")
        row.active = False
        row.save(update_fields=["active", "updated_at"])
        log_event("report.schedule.stopped", actor=person, obj=row)


def period(frequency: str, now: datetime) -> tuple[datetime, datetime]:
    days = 7 if frequency == "weekly" else 30
    return now - timedelta(days=days), now


def is_due(row: ReportSchedule, now: datetime) -> bool:
    if row.last_sent_at is None:
        return True
    return now - row.last_sent_at >= timedelta(days=7 if row.frequency == "weekly" else 30) - timedelta(
        minutes=5
    )


def window_filter(row: ReportSchedule, now: datetime) -> dict[str, str]:
    import jdatetime

    start, end = period(row.frequency, now)
    fmt = "%Y/%m/%d"
    return {
        **{k: v for k, v in row.filter.items() if k in FILTER_KEYS},
        "from": jdatetime.date.fromgregorian(date=timezone.localtime(start).date()).strftime(fmt),
        "to": jdatetime.date.fromgregorian(date=timezone.localtime(end).date()).strftime(fmt),
    }


def send_due(now: datetime | None = None) -> int:
    from identity.models import Person as PersonModel

    now = now or timezone.now()
    with system_context():
        rows = [r for r in ReportSchedule.objects.filter(active=True).order_by("id") if is_due(r, now)]
    sent = 0
    for row in rows:
        owner = PersonModel.objects.filter(pk=row.owner_id).first()
        if owner is None or not owner.is_active:
            continue
        with rls_context(owner.pk):
            report = base.get(owner, row.report_key)
            if report is None:
                continue  # rights were removed since the schedule was made
            filters = base.Filters.parse(window_filter(row, now))
            attachment = b""
            if row.delivery == "email":
                from reports.export import to_xlsx

                attachment = to_xlsx(report, report.build(owner, filters), filters)
        with transaction.atomic(), system_context():
            locked = ReportSchedule.objects.select_for_update().get(pk=row.pk)
            if not locked.active or not is_due(locked, now):
                continue
            locked.last_sent_at = now
            locked.save(update_fields=["last_sent_at", "updated_at"])
            notify(owner, "report.ready", ref=locked)
            log_event("report.schedule.sent", actor=None, obj=locked, after={"delivery": locked.delivery})
        if attachment:
            message = EmailMessage(
                subject=report.title,
                body=f"{report.title} - {filters.describe()}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[row.filter.get("email", "")],
            )
            message.attach(
                f"report_{row.report_key}.xlsx",
                attachment,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            message.send(fail_silently=True)
        sent += 1
    return sent
