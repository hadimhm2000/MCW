"""People, login, MFA, sessions, invite links, imports and bulk operations.

See docs/phase1/data_model_people.md and data_model_login_identity.md.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import TimeStampedModel


class PersonStatus(models.TextChoices):
    ACTIVE = "active", "فعال"
    INACTIVE = "inactive", "غیرفعال"
    PENDING = "pending", "در انتظار"


class PhoneVisibility(models.TextChoices):
    ALL = "all", "همه"
    CHAIN = "chain", "فقط زنجیره بالادست و همکاران من"


class AccountType(models.TextChoices):
    INTERNAL = "internal", "داخلی"
    EXTERNAL = "external", "بیرونی"


class Person(TimeStampedModel):
    """A person. `employee_code` is the unique key and the login name."""

    employee_code = models.CharField(max_length=40, unique=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    national_id_enc = models.BinaryField(null=True, blank=True, editable=False)
    phone = models.CharField(max_length=20, blank=True)
    photo_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    shift = models.ForeignKey(
        "org.Shift", null=True, blank=True, on_delete=models.PROTECT, related_name="people"
    )
    hire_date = models.DateField(null=True, blank=True)
    external_source = models.CharField(max_length=60, blank=True)
    external_id = models.CharField(max_length=100, blank=True)
    phone_visibility = models.CharField(
        max_length=8, choices=PhoneVisibility.choices, default=PhoneVisibility.ALL
    )
    account_type = models.CharField(max_length=10, choices=AccountType.choices, default=AccountType.INTERNAL)
    status = models.CharField(max_length=10, choices=PersonStatus.choices, default=PersonStatus.ACTIVE)
    deleted_at = models.DateTimeField(null=True, blank=True)
    scope_override = models.CharField(
        max_length=16, blank=True, help_text="Admin exception to the computed visibility scope (section 3.6)."
    )
    search_text = models.TextField(
        blank=True, editable=False, help_text="Normalized Persian text for search."
    )

    class Meta:
        db_table = "persons"
        ordering = ["last_name", "first_name"]
        indexes = [
            models.Index(fields=["shift"]),
            models.Index(fields=["photo_file"]),
            models.Index(fields=["status"]),
            models.Index(fields=["last_name", "first_name"]),
            models.Index(fields=["external_source", "external_id"]),
        ]

    def __str__(self) -> str:
        return self.full_name

    # Minimal interface so DRF and templates can treat a person like a user.
    is_anonymous = False

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def initials(self) -> str:
        return "".join(part[:1] for part in (self.first_name, self.last_name) if part)

    @property
    def is_active(self) -> bool:
        return self.status == PersonStatus.ACTIVE and self.deleted_at is None

    def save(self, *args: object, **kwargs: object) -> None:
        from core.text import normalize_fa

        self.search_text = normalize_fa(f"{self.first_name} {self.last_name} {self.employee_code}")
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        raise RuntimeError("People are never deleted; deactivate them.")


class Credential(TimeStampedModel):
    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="credential")
    pin_hash = models.CharField(max_length=200)
    failed_count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    pin_changed_at = models.DateTimeField(default=timezone.now)
    locked_by_owner_at = models.DateTimeField(
        null=True, blank=True, help_text="Set by the 'it wasn't me' link; only an admin can unlock."
    )

    class Meta:
        db_table = "credentials"


class MfaMethod(models.TextChoices):
    NONE = "none", "بدون مرحله دوم"
    SMS = "sms", "کد پیامکی"
    TOTP = "totp", "Authenticator"


class MfaSetting(TimeStampedModel):
    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="mfa")
    method = models.CharField(max_length=8, choices=MfaMethod.choices, default=MfaMethod.NONE)
    totp_secret_enc = models.BinaryField(null=True, blank=True, editable=False)
    pending_totp_secret_enc = models.BinaryField(null=True, blank=True, editable=False)
    enabled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "mfa_settings"


class MfaRecoveryCode(models.Model):
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="recovery_codes")
    code_hash = models.CharField(max_length=200)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "mfa_recovery_codes"
        indexes = [models.Index(fields=["person"])]


class MfaChallenge(models.Model):
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20)
    code_hash = models.CharField(max_length=200)
    expires_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "mfa_challenges"
        indexes = [models.Index(fields=["person"])]


class LoginSession(models.Model):
    """A login session of a person on a device (table `sessions`)."""

    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="login_sessions")
    key_hash = models.CharField(max_length=64, unique=True)
    device_label = models.CharField(max_length=200, blank=True)
    device_id = models.CharField(max_length=64, blank=True, help_text="Hash of the long-lived device cookie.")
    user_agent = models.CharField(max_length=500, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=30, blank=True)
    trusted_until = models.DateTimeField(null=True, blank=True)
    is_kiosk = models.BooleanField(default=False)
    mfa_at = models.DateTimeField(
        null=True, blank=True, help_text="When the second factor was passed in this session."
    )

    class Meta:
        db_table = "sessions"
        indexes = [models.Index(fields=["person", "ended_at"]), models.Index(fields=["device_id"])]


class LoginNotice(models.Model):
    session = models.ForeignKey(LoginSession, on_delete=models.PROTECT, related_name="notices")
    sms_log = models.ForeignKey(
        "core.SmsLog", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    deny_token_hash = models.CharField(max_length=64, unique=True)
    denied_at = models.DateTimeField(null=True, blank=True)
    locked_account = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "login_notices"
        indexes = [models.Index(fields=["session"]), models.Index(fields=["sms_log"])]


class InvitePurpose(models.TextChoices):
    ADD_COLLEAGUE = "add_colleague", "افزودن همکار"
    JOIN_CHANNEL = "join_channel", "پیوستن به کانال"
    JOIN_COLLAB = "join_collab", "پیوستن به کار مشترک"
    ACTIVATE_ACCOUNT = "activate_account", "فعال‌سازی حساب"
    REGISTER_KIOSK = "register_kiosk", "ثبت کیوسک"


class InviteLink(models.Model):
    token_hash = models.CharField(max_length=64, unique=True)
    purpose = models.CharField(max_length=20, choices=InvitePurpose.choices)
    target_type = models.CharField(max_length=60)
    target_id = models.CharField(max_length=64)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="created_invites")
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    revoked_at = models.DateTimeField(null=True, blank=True)
    needs_approval = models.BooleanField(default=False)

    class Meta:
        db_table = "invite_links"
        indexes = [models.Index(fields=["created_by"]), models.Index(fields=["used_by"])]


class InviteRequest(models.Model):
    """Created when a `needs_approval` link is used: approval comes later."""

    link = models.OneToOneField(InviteLink, on_delete=models.PROTECT, related_name="request")
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=12, default="pending")
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "invite_requests"
        indexes = [models.Index(fields=["person"]), models.Index(fields=["decided_by"])]


class ImportSource(models.TextChoices):
    API = "api", "API"
    FILE = "file", "فایل"
    MANUAL = "manual", "دستی"


class ImportStatus(models.TextChoices):
    PREVIEW = "preview", "پیش‌نمایش"
    APPLIED = "applied", "اعمال‌شده"
    FAILED = "failed", "ناموفق"
    CANCELLED = "cancelled", "لغوشده"


class ImportJob(TimeStampedModel):
    source = models.CharField(max_length=8, choices=ImportSource.choices)
    mapping = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=ImportStatus.choices, default=ImportStatus.PREVIEW)
    stats = models.JSONField(default=dict)
    deactivate_missing = models.BooleanField(default=False)
    created_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "import_jobs"
        indexes = [models.Index(fields=["created_by"])]


class ImportRowAction(models.TextChoices):
    CREATE = "create", "جدید"
    UPDATE = "update", "تغییر"
    SKIP = "skip", "بدون تغییر"
    DUPLICATE = "duplicate", "تکراری"
    ERROR = "error", "خطا"


class ImportRow(models.Model):
    job = models.ForeignKey(ImportJob, on_delete=models.PROTECT, related_name="rows")
    row_number = models.PositiveIntegerField()
    raw = models.JSONField()
    action = models.CharField(max_length=10, choices=ImportRowAction.choices)
    error_text = models.TextField(blank=True)

    class Meta:
        db_table = "import_rows"
        ordering = ["row_number"]
        indexes = [models.Index(fields=["job"])]


class ImportMappingProfile(TimeStampedModel):
    """A saved column mapping, so the admin maps the factory's HR file once."""

    name = models.CharField(max_length=100, unique=True)
    mapping = models.JSONField()
    created_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "import_mapping_profiles"
        indexes = [models.Index(fields=["created_by"])]


class HrApiSource(TimeStampedModel):
    """Generic REST adapter settings for an HR system (the key is stored encrypted)."""

    name = models.CharField(max_length=100, unique=True)
    url = models.URLField()
    api_key_enc = models.BinaryField(null=True, blank=True, editable=False)
    auth_header = models.CharField(max_length=60, default="Authorization")
    records_path = models.CharField(
        max_length=100, blank=True, help_text="Dotted path to the list in the JSON."
    )
    mapping = models.JSONField(default=dict)
    is_enabled = models.BooleanField(default=True)

    class Meta:
        db_table = "hr_api_sources"


class BulkKind(models.TextChoices):
    SET_SUPERIOR = "set_superior", "تعیین بالادست مستقیم"
    SET_SHIFT_SUPERVISOR = "set_shift_supervisor", "تعیین سرپرست شیفت"
    SET_SHIFT = "set_shift", "تعیین شیفت"
    MOVE_UNIT = "move_unit", "انتقال به واحد دیگر"


class BulkOperation(models.Model):
    actor = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=24, choices=BulkKind.choices)
    filter = models.JSONField(default=dict)
    changes = models.JSONField(default=list, help_text="Before and after for every person.")
    created_at = models.DateTimeField(default=timezone.now)
    applied_at = models.DateTimeField(null=True, blank=True)
    undo_until = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "bulk_operations"
        indexes = [models.Index(fields=["actor"])]
