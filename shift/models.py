"""Shift handover, delay records and the generic escalation engine tables
(data model: docs/phase2/data_model_shift_followup.md). Shift definitions live in org.Shift."""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import TimeStampedModel


class HandoverStatus(models.TextChoices):
    OPEN = "open", "باز"
    SUBMITTED = "submitted", "ثبت‌شده"
    LATE = "late", "با تأخیر"
    CONFIRMED = "confirmed", "تأییدشده توسط سرپرست"


class Handover(TimeStampedModel):
    unit = models.ForeignKey("org.Unit", on_delete=models.PROTECT, related_name="+")
    shift = models.ForeignKey("org.Shift", on_delete=models.PROTECT, related_name="handovers")
    shift_date = models.DateField(help_text="Local date the shift started on.")
    from_person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="handovers")
    position = models.ForeignKey(
        "org.Position", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=10, choices=HandoverStatus.choices, default=HandoverStatus.OPEN)
    due_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    supervisor_confirmed_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    supervisor_confirmed_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    client_uuid = models.UUIDField(null=True, blank=True, unique=True)

    class Meta:
        db_table = "handovers"
        constraints = [
            models.UniqueConstraint(
                fields=["from_person", "position", "shift", "shift_date"],
                name="handovers_one_per_person_shift",
            )
        ]


class HandoverSection(models.TextChoices):
    UNFINISHED = "unfinished", "کارهای نیمه‌تمام"
    OPEN_ISSUES = "open_issues", "مشکلات باز"
    WARNINGS = "warnings", "هشدارها"
    NOTES = "notes", "توضیحات"


class ItemSource(models.TextChoices):
    AUTO = "auto", "خودکار"
    MANUAL = "manual", "دستی"


class HandoverItem(models.Model):
    handover = models.ForeignKey(Handover, on_delete=models.PROTECT, related_name="items")
    task = models.ForeignKey("work.Task", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    request = models.ForeignKey(
        "work.Request", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    previous_item = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Open item carried over from the previous shift.",
    )
    section = models.CharField(
        max_length=12, choices=HandoverSection.choices, default=HandoverSection.UNFINISHED
    )
    text = models.TextField(blank=True)
    voice_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    source = models.CharField(max_length=8, choices=ItemSource.choices, default=ItemSource.MANUAL)
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "handover_items"
        ordering = ("id",)


class HandoverReceipt(models.Model):
    handover = models.ForeignKey(Handover, on_delete=models.PROTECT, related_name="receipts")
    to_person = models.ForeignKey(
        "identity.Person", on_delete=models.PROTECT, related_name="handover_receipts"
    )
    due_at = models.DateTimeField()
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "handover_receipts"
        constraints = [
            models.UniqueConstraint(fields=["handover", "to_person"], name="handover_receipts_unique"),
        ]


class DelayKind(models.TextChoices):
    HANDOVER_LATE = "handover_late", "تأخیر در ثبت تحویل شیفت"
    READ_LATE = "read_late", "تأخیر در خواندن تحویل شیفت"
    TASK_LATE = "task_late", "تأخیر در انجام کار"
    APPROVAL_LATE = "approval_late", "تأخیر در تأیید"
    ACK_LATE = "ack_late", "تأخیر در دیدن وظیفه"
    LETTER_LATE = "letter_late", "تأخیر در پاسخ نامه"


class DelayStatus(models.TextChoices):
    OPEN = "open", "باز"
    EXCUSED = "excused", "با دلیل"
    RESOLVED = "resolved", "پیگیری شد"


class DelayRecord(TimeStampedModel):
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="delay_records")
    kind = models.CharField(max_length=16, choices=DelayKind.choices)
    ref_type = models.CharField(max_length=40)
    ref_id = models.BigIntegerField()
    due_at = models.DateTimeField()
    actual_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=DelayStatus.choices, default=DelayStatus.OPEN)
    excused_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(blank=True)
    notified_person_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "delay_records"
        constraints = [
            models.UniqueConstraint(
                fields=["person", "kind", "ref_type", "ref_id"], name="delay_records_one_per_item"
            )
        ]
        indexes = [models.Index(fields=["person", "status"])]


class EscalationTarget(models.TextChoices):
    SELF = "self", "خود فرد"
    SUPERVISOR = "supervisor", "سرپرست"
    NEXT_SUPERIOR = "next_superior", "بالادست بعدی"
    HEAD = "head", "رئیس واحد"


class EscalationRule(TimeStampedModel):
    """One rung of a follow-up ladder. `kind` names the watched item (see shift.escalation.KINDS).

    The offset is relative to the item's reference time (negative = before). When `setting_key` is set,
    the minutes are read from that settings dict (`setting_field`) and `offset_minutes` only gives the
    sign, so the admin changes times in one place. `priority` is a comma list (blank = all).
    """

    kind = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    offset_minutes = models.IntegerField(default=0)
    setting_key = models.CharField(max_length=100, blank=True)
    setting_field = models.CharField(max_length=60, blank=True)
    priority = models.CharField(
        max_length=40, blank=True, help_text="Comma list of task priorities (blank = all)."
    )
    target = models.CharField(max_length=16, choices=EscalationTarget.choices)
    repeat_minutes = models.PositiveIntegerField(null=True, blank=True)
    records_delay = models.BooleanField(default=False)
    marks_delayed = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "escalation_rules"
        ordering = ("kind", "sort_order", "id")


class EscalationLog(models.Model):
    rule = models.ForeignKey(EscalationRule, on_delete=models.PROTECT, related_name="log")
    ref_type = models.CharField(max_length=40)
    ref_id = models.BigIntegerField()
    target_person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    seq = models.PositiveIntegerField(default=0, help_text="0 for the first alert, then one per repeat.")
    fired_at = models.DateTimeField(default=timezone.now)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "escalation_log"
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "ref_type", "ref_id", "target_person", "seq"],
                name="escalation_log_no_duplicates",
            )
        ]
