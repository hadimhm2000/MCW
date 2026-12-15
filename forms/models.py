"""Forms, versions, visibility, approval flows, submissions and signatures
(docs/phase3/data_model_forms_signature_print.md, section 9). Everything is admin data."""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import SoftDeleteModel, TimeStampedModel


class FormCategory(SoftDeleteModel):
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "form_categories"
        ordering = ("sort_order", "name")

    def __str__(self) -> str:
        return self.name


class Confidentiality(models.TextChoices):
    NORMAL = "normal", "عادی"
    LIMITED = "limited", "محدود"
    SECRET = "secret", "محرمانه"


class FormStatus(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    PUBLISHED = "published", "منتشرشده"
    ARCHIVED = "archived", "بایگانی"


class Form(TimeStampedModel):
    category = models.ForeignKey(
        FormCategory, null=True, blank=True, on_delete=models.PROTECT, related_name="forms"
    )
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=500, blank=True)
    keywords = models.CharField(max_length=500, blank=True)
    search_text = models.TextField(blank=True)  # search_key(title + keywords + description)
    owner_unit = models.ForeignKey(
        "org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confidentiality = models.CharField(
        max_length=10, choices=Confidentiality.choices, default=Confidentiality.NORMAL
    )
    status = models.CharField(max_length=10, choices=FormStatus.choices, default=FormStatus.DRAFT)
    current_version = models.ForeignKey(
        "forms.FormVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    requires_approver_signature = models.BooleanField(default=False)
    # set while the draft came from a PDF/image and the admin has not reviewed it yet (step 3.7)
    needs_review = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "forms"
        indexes = [
            models.Index(fields=["category"]),
            models.Index(fields=["owner_unit"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self) -> str:
        return self.title


class FormVersion(models.Model):
    """Append-only: a publish or an edit creates a new row; old submissions keep theirs."""

    form = models.ForeignKey(Form, on_delete=models.PROTECT, related_name="versions")
    version_no = models.PositiveIntegerField()
    schema = models.JSONField(default=dict)
    source_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # a draft made by the PDF/image import; the admin must save an edit before it can be published
    from_import = models.BooleanField(default=False)
    edited_at = models.DateTimeField(null=True, blank=True)  # last admin save of this draft
    edited_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "form_versions"
        constraints = [models.UniqueConstraint(fields=["form", "version_no"], name="form_versions_uniq")]


class VisibilityTarget(models.TextChoices):
    UNIT = "unit", "واحد (با زیرمجموعه)"
    POSITION = "position", "پست"
    TEMPLATE = "template", "قالب دسترسی"
    PERSON = "person", "فرد"


class FormVisibility(models.Model):
    form = models.ForeignKey(Form, on_delete=models.PROTECT, related_name="visibility")
    target_type = models.CharField(max_length=10, choices=VisibilityTarget.choices)
    target_id = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "form_visibility"
        indexes = [models.Index(fields=["form"]), models.Index(fields=["target_type", "target_id"])]


class FormFlow(TimeStampedModel):
    """Approval path. steps: [{"mode": "approve"|"seen", "positions": [ids], "people": [ids]}] in order."""

    form = models.OneToOneField(Form, on_delete=models.PROTECT, related_name="flow")
    steps = models.JSONField(default=list, blank=True)
    default_to_direct_superior = models.BooleanField(default=True)

    class Meta:
        db_table = "form_flows"


class FormFavorite(models.Model):
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    form = models.ForeignKey(Form, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "form_favorites"
        constraints = [models.UniqueConstraint(fields=["person", "form"], name="form_favorites_uniq")]


class SubmissionStatus(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    SIGNED = "signed", "امضاشده"
    IN_REVIEW = "in_review", "در حال بررسی"
    APPROVED = "approved", "تأییدشده"
    REJECTED = "rejected", "رد شده"
    CANCELLED = "cancelled", "لغو شده"


class Submission(TimeStampedModel):
    form_version = models.ForeignKey(FormVersion, on_delete=models.PROTECT, related_name="submissions")
    submitter = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    data = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=SubmissionStatus.choices, default=SubmissionStatus.DRAFT)
    content_hash = models.CharField(max_length=64, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    locked = models.BooleanField(default=False)
    client_uuid = models.UUIDField(unique=True)
    number = models.CharField(max_length=20, blank=True)  # shown on the official print
    current_step = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "submissions"
        indexes = [
            models.Index(fields=["submitter"]),
            models.Index(fields=["form_version"]),
            models.Index(fields=["status"]),
        ]


class StepDecision(models.TextChoices):
    PENDING = "pending", "در انتظار"
    SEEN = "seen", "دیدم"
    APPROVED = "approved", "تأیید"
    REJECTED = "rejected", "رد"


class SubmissionStep(TimeStampedModel):
    submission = models.ForeignKey(Submission, on_delete=models.PROTECT, related_name="steps")
    step_no = models.PositiveSmallIntegerField()
    mode = models.CharField(max_length=10, default="approve")  # approve / seen
    approver = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    approver_position = models.ForeignKey(
        "org.Position", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decision = models.CharField(max_length=10, choices=StepDecision.choices, default=StepDecision.PENDING)
    seen_at = models.DateTimeField(null=True, blank=True)
    comment = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    signature = models.ForeignKey(
        "forms.Signature", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    due_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "submission_steps"
        indexes = [models.Index(fields=["submission"]), models.Index(fields=["approver"])]


class Signature(models.Model):
    """Append-only signature record (who, when, device, image, the content fingerprint it covered)."""

    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    target_type = models.CharField(max_length=12)  # submission / letter / step
    target_id = models.BigIntegerField()
    image_file = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    signed_at = models.DateTimeField(default=timezone.now)
    device = models.CharField(max_length=200, blank=True)
    content_hash = models.CharField(max_length=64)
    pin_verified = models.BooleanField(default=False)

    class Meta:
        db_table = "signatures"
        indexes = [models.Index(fields=["person"]), models.Index(fields=["target_type", "target_id"])]


class ImportStatus(models.TextChoices):
    PENDING = "pending", "در صف پردازش"
    DONE = "done", "پیش‌نویس آماده است"
    FAILED = "failed", "پردازش نشد"


class FormImport(TimeStampedModel):
    """One PDF/image upload turned into a draft form (step 3.7). Processed in a sandboxed worker."""

    form = models.ForeignKey(Form, on_delete=models.PROTECT, related_name="imports")
    source_file = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    # rendered page images shown next to the draft (StoredFile ids, in page order)
    page_files = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=ImportStatus.choices, default=ImportStatus.PENDING)
    method = models.CharField(max_length=10, blank=True)  # text / ocr / none
    pages = models.PositiveSmallIntegerField(default=0)
    found_fields = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "form_imports"
        indexes = [models.Index(fields=["form"])]


class Letterhead(TimeStampedModel):
    """Official letterhead (map 11.6): admin data, several per factory (units, affiliated companies)."""

    name = models.CharField(max_length=120)
    unit = models.ForeignKey("org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    logo_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Full design of the letterhead (PNG made from an uploaded image, PDF or layered PSD): drawn behind
    # every printed page; the text then starts below fields["top_mm"] and ends above fields["bottom_mm"].
    background_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # company, address, phone, fax, website, footer (+ top_mm, bottom_mm with a background)
    fields = models.JSONField(default=dict, blank=True)
    is_default = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "letterheads"
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True, active=True),
                name="letterheads_one_default",
            )
        ]

    def __str__(self) -> str:
        return self.name


class PrintStatus(models.TextChoices):
    PENDING = "pending", "در حال ساخت"
    DONE = "done", "آماده"
    FAILED = "failed", "ساخته نشد"


class PrintLog(models.Model):
    """Every official print/PDF (who, what, when, which letterhead, watermark, verification QR)."""

    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    target_type = models.CharField(max_length=20)  # submission / letter
    target_id = models.BigIntegerField()
    letterhead = models.ForeignKey(Letterhead, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    watermark_text = models.CharField(max_length=200)
    qr_token = models.CharField(max_length=64, unique=True)  # SHA-256 of the token printed in the QR
    status = models.CharField(max_length=10, choices=PrintStatus.choices, default=PrintStatus.PENDING)
    pdf_file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    downloads = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "print_logs"
        indexes = [models.Index(fields=["target_type", "target_id"]), models.Index(fields=["person"])]
