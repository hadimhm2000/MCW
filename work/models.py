"""Requests, tasks and collaboration (data model: docs/phase2/data_model_requests_tasks.md and
data_model_collaboration.md). Nothing factory-specific: request types are admin data."""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import SoftDeleteModel, TimeStampedModel


class Priority(models.TextChoices):
    NORMAL = "normal", "عادی"
    IMPORTANT = "important", "مهم"
    URGENT = "urgent", "فوری"


PRIORITY_ORDER: dict[str, int] = {"urgent": 0, "important": 1, "normal": 2}


class ButtonStyle(models.TextChoices):
    DEFAULT = "default", "عادی"
    DANGER = "danger", "قرمز (حادثه و خطر)"


class TypeAction(models.TextChoices):
    REQUEST = "request", "ثبت درخواست"
    FORMS = "forms", "باز کردن فهرست فرم‌ها"


class RequestType(SoftDeleteModel):
    """Admin-managed kind of request (section 6.1). `code` is what home buttons and imports refer to."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    icon = models.CharField(max_length=40, default="file-text")
    responder_unit = models.ForeignKey(
        "org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="request_types"
    )
    due_hours = models.JSONField(
        default=dict, blank=True, help_text='{"urgent": 1, "important": 8, "normal": 24}'
    )
    default_priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    needs_supervisor_approval = models.BooleanField(default=True)
    big_button = models.BooleanField(default=True)
    button_style = models.CharField(max_length=10, choices=ButtonStyle.choices, default=ButtonStyle.DEFAULT)
    action = models.CharField(max_length=10, choices=TypeAction.choices, default=TypeAction.REQUEST)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "request_types"
        ordering = ("sort_order", "id")

    def __str__(self) -> str:
        return self.name


class RequestStatus(models.TextChoices):
    SUBMITTED = "submitted", "ثبت‌شده"
    REJECTED = "rejected", "رد شده"
    APPROVED = "approved", "تأییدشده"
    ASSIGNED = "assigned", "ارجاع‌شده"
    SEEN = "seen", "دیده شد"
    IN_PROGRESS = "in_progress", "در حال انجام"
    RETURNED = "returned", "بازگردانده شد"
    DONE = "done", "تکمیل‌شده"
    CLOSED = "closed", "بسته"
    CANCELLED = "cancelled", "لغو شده"


class Request(TimeStampedModel):
    client_uuid = models.UUIDField(null=True, blank=True, unique=True)
    type = models.ForeignKey(RequestType, on_delete=models.PROTECT, related_name="requests")
    requester = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="requests")
    requester_position = models.ForeignKey(
        "org.Position", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    unit = models.ForeignKey("org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    place_text = models.CharField(max_length=200, blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=RequestStatus.choices, default=RequestStatus.SUBMITTED)
    approval_position = models.ForeignKey(
        "org.Position",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Post whose holder or delegate decides (direct upstream).",
    )
    approval_person = models.ForeignKey(
        "identity.Person",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Person-level upstream override (reports_to).",
    )
    approver = models.ForeignKey(
        "identity.Person",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Who actually decided.",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    skipped_approval = models.BooleanField(default=False)
    reject_reason = models.TextField(blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "requests"
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["requester", "status"]),
            models.Index(fields=["approval_position", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.type.name} #{self.pk}"


class RoleLabel(models.TextChoices):
    RESPONSIBLE = "responsible", "مسئول"
    WORKER = "worker", "کارگر"
    REPAIRER = "repairer", "تعمیرکار"


class TaskStatus(models.TextChoices):
    ASSIGNED = "assigned", "ارجاع‌شده"
    SEEN = "seen", "دیده شد"
    IN_PROGRESS = "in_progress", "در حال انجام"
    DECLINED = "declined", "نمی‌توانم"
    DONE = "done", "انجام شد"
    CLOSED = "closed", "بسته"


OPEN_TASK_STATUSES = (TaskStatus.ASSIGNED, TaskStatus.SEEN, TaskStatus.IN_PROGRESS, TaskStatus.DECLINED)


class DeclineReason(models.TextChoices):
    BUSY = "busy", "مشغولم"
    NO_SKILL = "no_skill", "مهارتش را ندارم"
    ON_LEAVE = "on_leave", "مرخصی هستم"
    NO_PART = "no_part", "قطعه ندارم"
    OTHER = "other", "دلیل دیگر"


class Task(TimeStampedModel):
    request = models.ForeignKey(
        Request, null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    collab = models.ForeignKey(
        "work.CollabProject", null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    role_label = models.CharField(max_length=12, choices=RoleLabel.choices, default=RoleLabel.WORKER)
    assigned_to = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="tasks")
    assigned_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    supervisor = models.ForeignKey(
        "identity.Person",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Who gets the task back after a return or the re-assignment cap.",
    )
    status = models.CharField(max_length=12, choices=TaskStatus.choices, default=TaskStatus.ASSIGNED)
    assigned_at = models.DateTimeField(default=timezone.now)
    seen_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.CharField(max_length=12, choices=DeclineReason.choices, blank=True)
    decline_note = models.TextField(blank=True)
    reassign_count = models.PositiveSmallIntegerField(default=0)
    due_at = models.DateTimeField(null=True, blank=True)
    done_note = models.TextField(blank=True)
    is_delayed = models.BooleanField(default=False)
    delayed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "tasks"
        indexes = [
            models.Index(fields=["assigned_to", "status"]),
            models.Index(fields=["status", "due_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(reassign_count__lte=10), name="tasks_reassign_count_sane"
            ),
        ]

    def __str__(self) -> str:
        return self.title


class TaskTransfer(models.Model):
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="transfers")
    from_person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    to_person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=12, choices=DeclineReason.choices, blank=True)
    note = models.TextField(blank=True)
    at = models.DateTimeField(default=timezone.now)
    by_supervisor_return = models.BooleanField(default=False)

    class Meta:
        db_table = "task_transfers"
        ordering = ("at", "id")


class Attachment(models.Model):
    """Media linked to a request, a task or a handover item (file service of phase 1)."""

    owner_type = models.CharField(max_length=40)
    owner_id = models.BigIntegerField()
    file = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    added_by = models.ForeignKey("identity.Person", null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "attachments"
        indexes = [models.Index(fields=["owner_type", "owner_id"])]


# --- collaboration (section 8.3 and request 15) ------------------------------------------------


class ColleagueStatus(models.TextChoices):
    PENDING = "pending", "در انتظار تأیید"
    APPROVED = "approved", "تأییدشده"
    REJECTED = "rejected", "رد شده"


class Colleague(TimeStampedModel):
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="colleague_links")
    colleague = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=ColleagueStatus.choices, default=ColleagueStatus.PENDING)
    needs_other_approval = models.BooleanField(default=False)
    approved_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    other_approved_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    via_link = models.ForeignKey(
        "identity.InviteLink", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "colleagues"
        constraints = [
            models.UniqueConstraint(fields=["person", "colleague"], name="colleagues_unique_pair"),
            models.CheckConstraint(
                condition=~models.Q(person=models.F("colleague")), name="colleagues_not_self"
            ),
        ]


class CollabStatus(models.TextChoices):
    PENDING = "pending", "در انتظار تأیید"
    ACTIVE = "active", "فعال"
    DONE = "done", "تمام‌شده"


class CollabProject(TimeStampedModel):
    title = models.CharField(max_length=200)
    goal = models.TextField(blank=True)
    creator = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=CollabStatus.choices, default=CollabStatus.PENDING)
    due_at = models.DateTimeField(null=True, blank=True)
    chat_channel_id = models.BigIntegerField(null=True, blank=True, help_text="Messenger channel (phase 3).")

    class Meta:
        db_table = "collab_projects"


class CollabMember(TimeStampedModel):
    project = models.ForeignKey(CollabProject, on_delete=models.PROTECT, related_name="members")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=60, blank=True)
    approved_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=ColleagueStatus.choices, default=ColleagueStatus.PENDING)

    class Meta:
        db_table = "collab_members"
        constraints = [models.UniqueConstraint(fields=["project", "person"], name="collab_members_unique")]


class CollabItem(TimeStampedModel):
    project = models.ForeignKey(CollabProject, on_delete=models.PROTECT, related_name="items")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=TaskStatus.choices, default=TaskStatus.ASSIGNED)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "collab_items"


class PersonalTodo(SoftDeleteModel):
    """A private note-to-self item. Only its owner can read or change it (RLS, no system bypass);
    the text is never logged."""

    owner = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    text = models.CharField(max_length=500)
    done_at = models.DateTimeField(null=True, blank=True)
    client_uuid = models.UUIDField(unique=True)

    class Meta:
        db_table = "personal_todos"
        indexes = [models.Index(fields=["owner", "done_at"], name="personal_todos_owner_idx")]
