"""Letters (docs/phase3/data_model_letters.md, section 8): an office mailbox separate from chat."""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import TimeStampedModel


class LetterCounter(models.Model):
    """One row per Jalali year; the row lock serialises numbering (no duplicate numbers)."""

    year = models.PositiveIntegerField(primary_key=True)
    last_serial = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "letter_counters"


class Confidentiality(models.TextChoices):
    NORMAL = "normal", "عادی"
    LIMITED = "limited", "محدود"
    SECRET = "secret", "محرمانه"


class Urgency(models.TextChoices):
    NORMAL = "normal", "عادی"
    URGENT = "urgent", "فوری"
    IMMEDIATE = "immediate", "خیلی فوری"


class LetterKind(models.TextChoices):
    INTERNAL = "internal", "داخلی"
    INCOMING = "incoming", "وارده"


class LetterStatus(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    SENT = "sent", "ارسال‌شده"
    CANCELLED = "cancelled", "لغو شده"


class Letter(TimeStampedModel):
    year = models.PositiveIntegerField(null=True, blank=True)
    serial = models.PositiveIntegerField(null=True, blank=True)
    number_text = models.CharField(max_length=20, blank=True)  # "1405/0012"
    kind = models.CharField(max_length=10, choices=LetterKind.choices, default=LetterKind.INTERNAL)
    sender = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    sender_position = models.ForeignKey(
        "org.Position", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    external_sender = models.CharField(max_length=200, blank=True)  # incoming paper letters
    external_number = models.CharField(max_length=60, blank=True)
    subject = models.CharField(max_length=250)
    body = models.TextField(blank=True)  # never logged
    search_text = models.TextField(blank=True)  # number, subject, sender (not the body)
    confidentiality = models.CharField(
        max_length=10, choices=Confidentiality.choices, default=Confidentiality.NORMAL
    )
    urgency = models.CharField(max_length=10, choices=Urgency.choices, default=Urgency.NORMAL)
    reply_due_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=LetterStatus.choices, default=LetterStatus.DRAFT)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="replies"
    )
    letterhead = models.ForeignKey(
        "forms.Letterhead", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    signature = models.ForeignKey(
        "forms.Signature", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    content_hash = models.CharField(max_length=64, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sender_archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "letters"
        constraints = [models.UniqueConstraint(fields=["year", "serial"], name="letters_number_uniq")]
        indexes = [
            models.Index(fields=["sender"]),
            models.Index(fields=["status"]),
            models.Index(fields=["number_text"]),
        ]

    def __str__(self) -> str:
        return self.number_text or f"draft-{self.pk}"


class RecipientKind(models.TextChoices):
    TO = "to", "گیرنده"
    CC = "cc", "رونوشت"
    REF = "ref", "ارجاع"


class RecipientStatus(models.TextChoices):
    NEW = "new", "تازه"
    SEEN = "seen", "دیده شد"
    REPLIED = "replied", "پاسخ داده شد"
    FORWARDED = "forwarded", "ارجاع شد"
    ARCHIVED = "archived", "بایگانی"


class LetterRecipient(models.Model):
    letter = models.ForeignKey(Letter, on_delete=models.PROTECT, related_name="recipients")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=4, choices=RecipientKind.choices, default=RecipientKind.TO)
    status = models.CharField(max_length=10, choices=RecipientStatus.choices, default=RecipientStatus.NEW)
    seen_at = models.DateTimeField(null=True, blank=True)
    added_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    note = models.CharField(max_length=500, blank=True)  # referral note
    created_at = models.DateTimeField(default=timezone.now)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "letter_recipients"
        indexes = [models.Index(fields=["person", "status"]), models.Index(fields=["letter"])]


class LetterAction(models.Model):
    """Append-only history: sent, seen, replied, forwarded, archived, registered, printed."""

    letter = models.ForeignKey(Letter, on_delete=models.PROTECT, related_name="actions")
    actor = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=12)
    note = models.CharField(max_length=500, blank=True)
    to_person = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "letter_actions"
        indexes = [models.Index(fields=["letter"])]


class LetterFile(models.Model):
    letter = models.ForeignKey(Letter, on_delete=models.PROTECT, related_name="files")
    file = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    is_scan = models.BooleanField(default=False)  # the paper original registered by the secretariat
    added_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "letter_files"
        indexes = [models.Index(fields=["letter"])]
