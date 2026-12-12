"""Core tables: settings, activity log, notifications, SMS log and files.

Table and field names follow docs/phase1/data_model_*.md and
docs/common/data_model_00_principles_settings_relations.md.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Adds creation and update timestamps (stored in UTC)."""

    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class RecordStatus(models.TextChoices):
    ACTIVE = "active", "فعال"
    INACTIVE = "inactive", "غیرفعال"


class SoftDeleteModel(TimeStampedModel):
    """Business rows are never hard-deleted: they become inactive (AGENTS.md rule 2)."""

    status = models.CharField(max_length=16, choices=RecordStatus.choices, default=RecordStatus.ACTIVE)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True

    @property
    def is_active(self) -> bool:
        return self.status == RecordStatus.ACTIVE and self.deleted_at is None

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        raise RuntimeError("Hard delete is not allowed. Use a service that deactivates the row.")


# --- Settings (section 13) --------------------------------------------------


class Setting(TimeStampedModel):
    """Key/value business settings. Defaults and types live in `core.settings_registry`."""

    key = models.CharField(max_length=100)
    value = models.JSONField()
    scope = models.CharField(max_length=50, default="global")
    updated_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "settings"
        constraints = [models.UniqueConstraint(fields=["key", "scope"], name="settings_key_scope_uniq")]
        indexes = [models.Index(fields=["updated_by"])]

    def __str__(self) -> str:
        return f"{self.key}@{self.scope}"


class Holiday(TimeStampedModel):
    """Official holidays of the factory calendar (editable by the admin)."""

    date = models.DateField(unique=True)
    title = models.CharField(max_length=200)

    class Meta:
        db_table = "holidays"
        ordering = ["date"]


# --- Activity log (section 12) ----------------------------------------------


class ActivityEvent(models.Model):
    """Append-only audit trail with a hash chain. UPDATE/DELETE are blocked by a DB trigger."""

    actor = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    unit = models.ForeignKey("org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    device = models.CharField(max_length=200, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, unique=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "activity_events"
        indexes = [
            models.Index(fields=["actor"]),
            models.Index(fields=["unit"]),
            models.Index(fields=["action"]),
            models.Index(fields=["object_type", "object_id"]),
            models.Index(fields=["at"]),
        ]


class RecordView(models.Model):
    """Who viewed which sensitive record (a person can see who opened their history)."""

    viewer = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    target_type = models.CharField(max_length=100)
    target_id = models.CharField(max_length=64)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "record_views"
        indexes = [models.Index(fields=["viewer"]), models.Index(fields=["target_type", "target_id"])]


class ReportSchedule(TimeStampedModel):
    owner = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    report_key = models.CharField(max_length=100)
    filter = models.JSONField(default=dict, blank=True)
    frequency = models.CharField(max_length=30)
    delivery = models.CharField(max_length=30)
    active = models.BooleanField(default=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "report_schedules"
        indexes = [models.Index(fields=["owner"])]


# --- Notifications and SMS (section 11) -------------------------------------


class NotificationLevel(models.TextChoices):
    URGENT = "urgent", "فوری"
    IMPORTANT = "important", "مهم"
    NORMAL = "normal", "عادی"
    INFO = "info", "اطلاع"


class Notification(TimeStampedModel):
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="notifications")
    kind = models.CharField(max_length=60)
    level = models.CharField(
        max_length=16, choices=NotificationLevel.choices, default=NotificationLevel.NORMAL
    )
    title = models.CharField(max_length=200, help_text="Never put sensitive content here.")
    ref_type = models.CharField(max_length=60, blank=True)
    ref_id = models.CharField(max_length=64, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    push_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notifications"
        indexes = [models.Index(fields=["person", "read_at"])]


class NotificationPref(TimeStampedModel):
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=60)
    muted = models.BooleanField(default=False)
    quiet_outside_shift = models.BooleanField(default=False)

    class Meta:
        db_table = "notification_prefs"
        constraints = [models.UniqueConstraint(fields=["person", "kind"], name="notification_prefs_uniq")]
        indexes = [models.Index(fields=["person"])]


class PushSubscription(TimeStampedModel):
    """A browser's Web Push endpoint for one person (one row per device/browser)."""

    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)
    failures = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "push_subscriptions"
        indexes = [models.Index(fields=["person", "is_active"])]


class ClientOperation(models.Model):
    """One offline action sent by a device (AGENTS.md rule 8). The unique client_uuid makes every
    resend return the first answer instead of doing the work twice."""

    client_uuid = models.UUIDField(unique=True)
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=40)
    status = models.CharField(max_length=12)  # applied / conflict / rejected
    result = models.JSONField(default=dict, blank=True)
    client_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "client_operations"
        indexes = [models.Index(fields=["person", "received_at"])]


class SmsKind(models.TextChoices):
    LOGIN = "login", "ورود"
    OTP = "otp", "کد تأیید"
    URGENT = "urgent", "فوری"
    LETTER = "letter", "نامه"


class SmsLog(TimeStampedModel):
    """One row per SMS. The message text (and any code) is never stored."""

    person = models.ForeignKey("identity.Person", null=True, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=SmsKind.choices)
    provider_ref = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, default="queued")
    sent_at = models.DateTimeField(null=True, blank=True)
    cost_units = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "sms_log"
        indexes = [models.Index(fields=["person"]), models.Index(fields=["status"])]


# --- Files (section 11) ------------------------------------------------------


class FileKind(models.TextChoices):
    PHOTO = "photo", "عکس"
    VIDEO = "video", "ویدیو"
    VOICE = "voice", "صدا"
    DOC = "doc", "سند"
    SIGNATURE = "signature", "امضا"
    LOGO = "logo", "لوگو"
    PDF_SOURCE = "pdf_source", "PDF فرم"


class ScanStatus(models.TextChoices):
    PENDING = "pending", "در انتظار"
    CLEAN = "clean", "سالم"
    INFECTED = "infected", "آلوده"
    SKIPPED = "skipped", "بدون اسکن"


class StoredFile(TimeStampedModel):
    """A stored file record. The bytes live in MinIO (or local disk in development)."""

    owner = models.ForeignKey("identity.Person", null=True, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=FileKind.choices)
    purpose = models.CharField(max_length=60, blank=True)
    mime = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    duration_sec = models.PositiveIntegerField(null=True, blank=True)
    storage_path = models.CharField(max_length=500, unique=True)
    sha256 = models.CharField(max_length=64)
    original_name = models.CharField(max_length=255, blank=True)
    scanned_at = models.DateTimeField(null=True, blank=True)
    scan_status = models.CharField(max_length=16, choices=ScanStatus.choices, default=ScanStatus.PENDING)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Retention date.")
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "files"
        indexes = [
            models.Index(fields=["owner"]),
            models.Index(fields=["sha256"]),
            models.Index(fields=["expires_at"]),
        ]
