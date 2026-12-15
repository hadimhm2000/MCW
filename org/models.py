"""Organization tables: units, positions, tree paths, duties, templates, shifts, assignments.

See docs/phase1/data_model_org.md and data_model_people.md (shifts, person_positions, delegations).
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.models import RecordStatus, SoftDeleteModel, TimeStampedModel


class UnitKind(models.TextChoices):
    BOARD = "board", "هیئت مدیره"
    MANAGEMENT = "management", "مدیریت"
    UNIT = "unit", "واحد"
    SECTION = "section", "بخش"


class Unit(SoftDeleteModel):
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=16, choices=UnitKind.choices, default=UnitKind.UNIT)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "units"
        ordering = ["sort_order", "id"]
        indexes = [models.Index(fields=["parent"]), models.Index(fields=["name"])]

    def __str__(self) -> str:
        return self.name


class Scope(models.TextChoices):
    """Visibility scopes, ordered from narrow to wide (section 3.6)."""

    SELF = "self", "فقط خود"
    SHIFT = "shift", "شیفت"
    BRANCH = "branch", "شاخه"
    MANAGEMENT = "management", "مدیریت"
    ALL = "all", "کل"


SCOPE_RANK: dict[str, int] = {s.value: i for i, s in enumerate(Scope)}


class Permission(models.Model):
    """Fixed catalogue of permission codes (system data, see org.permissions_catalog)."""

    key = models.CharField(max_length=60, unique=True)
    title = models.CharField(max_length=200)
    sensitive = models.BooleanField(default=False, help_text="Only the admin may grant it.")

    class Meta:
        db_table = "permissions"
        ordering = ["key"]

    def __str__(self) -> str:
        return self.key


class PermissionTemplate(TimeStampedModel):
    """A bundle of permissions. The 8 system templates are seeded; admins may add more."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=100)
    base_scope = models.CharField(max_length=16, choices=Scope.choices, default=Scope.SELF)
    permissions = models.ManyToManyField(Permission, through="TemplatePermission", related_name="templates")
    is_system = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=RecordStatus.choices, default=RecordStatus.ACTIVE)

    class Meta:
        db_table = "permission_templates"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name


class TemplatePermission(models.Model):
    template = models.ForeignKey(PermissionTemplate, on_delete=models.CASCADE)
    permission = models.ForeignKey(Permission, on_delete=models.PROTECT)

    class Meta:
        db_table = "template_permissions"
        constraints = [
            models.UniqueConstraint(fields=["template", "permission"], name="template_permissions_uniq")
        ]
        indexes = [models.Index(fields=["template"]), models.Index(fields=["permission"])]


class PositionLevel(models.TextChoices):
    CEO = "ceo", "مدیرعامل"
    MANAGER = "manager", "مدیر"
    HEAD = "head", "رئیس"
    SUPERVISOR = "supervisor", "سرپرست"
    EXPERT = "expert", "کارشناس"
    STAFF = "staff", "اجرایی"


class Position(SoftDeleteModel):
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="positions")
    parent_position = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    title = models.CharField(max_length=200)
    level = models.CharField(max_length=16, choices=PositionLevel.choices, default=PositionLevel.STAFF)
    template = models.ForeignKey(PermissionTemplate, on_delete=models.PROTECT, related_name="positions")
    is_shift_position = models.BooleanField(default=False)
    is_complete = models.BooleanField(default=True)
    is_board = models.BooleanField(default=False, help_text="Board/assembly: the only rows without a parent.")
    home_buttons = models.JSONField(default=list, blank=True)
    sort_order = models.IntegerField(default=0)
    created_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "positions"
        ordering = ["sort_order", "id"]
        indexes = [
            models.Index(fields=["unit"]),
            models.Index(fields=["parent_position"]),
            models.Index(fields=["template"]),
            models.Index(fields=["title"]),
            models.Index(fields=["created_by"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(parent_position__isnull=False) | models.Q(is_board=True),
                name="positions_only_board_without_parent",
            ),
            models.CheckConstraint(
                condition=~models.Q(parent_position=models.F("id")), name="positions_not_own_parent"
            ),
        ]

    def __str__(self) -> str:
        return self.title


class PositionPath(models.Model):
    """Closure table: one row per (ancestor, descendant) pair, including depth 0 (self)."""

    ancestor = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="descendant_paths")
    descendant = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="ancestor_paths")
    depth = models.PositiveIntegerField()

    class Meta:
        db_table = "position_paths"
        constraints = [
            models.UniqueConstraint(fields=["ancestor", "descendant"], name="position_paths_uniq"),
            models.CheckConstraint(
                condition=models.Q(depth=0, ancestor=models.F("descendant"))
                | (models.Q(depth__gt=0) & ~models.Q(ancestor=models.F("descendant"))),
                name="position_paths_no_self_loop",
            ),
        ]
        indexes = [models.Index(fields=["ancestor"]), models.Index(fields=["descendant"])]


class DutyFrequency(models.TextChoices):
    DAILY = "daily", "روزانه"
    WEEKLY = "weekly", "هفتگی"
    MONTHLY = "monthly", "ماهانه"
    SHIFT_START = "shift_start", "شروع شیفت"
    SHIFT_END = "shift_end", "پایان شیفت"
    NONE = "none", "بدون تکرار"


class PositionDuty(SoftDeleteModel):
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="duties")
    person = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    frequency = models.CharField(max_length=16, choices=DutyFrequency.choices, default=DutyFrequency.NONE)
    needs_approval = models.BooleanField(default=False)
    starts_on = models.DateField(null=True, blank=True, help_text="Empty in the form = the day it was sent.")
    due_on = models.DateField(null=True, blank=True, help_text="Deadline to finish (optional).")
    note = models.TextField(blank=True, help_text="Extra details (توضیحات تکمیلی).")
    version = models.PositiveIntegerField(default=1)
    set_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "position_duties"
        indexes = [
            models.Index(fields=["position"]),
            models.Index(fields=["person"]),
            models.Index(fields=["set_by"]),
        ]


class DutyAck(models.Model):
    duty = models.ForeignKey(PositionDuty, on_delete=models.PROTECT, related_name="acks")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    version = models.PositiveIntegerField()
    seen_at = models.DateTimeField(default=timezone.now)  # «دریافت شد»
    done_at = models.DateTimeField(null=True, blank=True)  # «اتمام انجام کار»
    done_note = models.TextField(blank=True)

    class Meta:
        db_table = "duty_acks"
        constraints = [models.UniqueConstraint(fields=["duty", "person", "version"], name="duty_acks_uniq")]
        indexes = [models.Index(fields=["duty"]), models.Index(fields=["person"])]


class PositionChange(models.Model):
    """Structure change log (in addition to activity_events)."""

    actor = models.ForeignKey("identity.Person", null=True, on_delete=models.PROTECT, related_name="+")
    object = models.CharField(max_length=100)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "position_changes"
        indexes = [models.Index(fields=["actor"]), models.Index(fields=["at"])]


class Shift(SoftDeleteModel):
    name = models.CharField(max_length=60, unique=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    crosses_midnight = models.BooleanField(default=False)
    works_on_holidays = models.BooleanField(
        default=True, help_text="False = no shift (and no handover) on official holidays, e.g. day work."
    )

    class Meta:
        db_table = "shifts"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name


class PersonPosition(TimeStampedModel):
    """Assignment of a person to a position. A person may hold several posts."""

    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="assignments")
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="assignments")
    is_primary = models.BooleanField(default=True)
    starts_on = models.DateField(default=timezone.localdate)
    ends_on = models.DateField(null=True, blank=True)
    # Person-level overrides set by bulk assignment (section 4.2). Null = follow the tree.
    reports_to = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    shift_supervisor = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "person_positions"
        indexes = [
            models.Index(fields=["person"]),
            models.Index(fields=["position"]),
            models.Index(fields=["reports_to"]),
            models.Index(fields=["shift_supervisor"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["person", "position"],
                condition=models.Q(ends_on__isnull=True),
                name="person_positions_one_open_per_pair",
            ),
        ]


class Delegation(TimeStampedModel):
    """Temporary substitute for a position (leave, mission)."""

    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="delegations")
    delegate_person = models.ForeignKey(
        "identity.Person", on_delete=models.PROTECT, related_name="delegations"
    )
    from_at = models.DateTimeField()
    to_at = models.DateTimeField()
    set_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "delegations"
        indexes = [
            models.Index(fields=["position"]),
            models.Index(fields=["delegate_person"]),
            models.Index(fields=["set_by"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(to_at__gt=models.F("from_at")), name="delegations_valid_range"
            )
        ]


class OverrideEffect(models.TextChoices):
    GRANT = "grant", "افزودن"
    REVOKE = "revoke", "سلب"


class PersonPermissionOverride(TimeStampedModel):
    """Per-person extra grant or revocation. A revocation always wins over a grant."""

    person = models.ForeignKey(
        "identity.Person", on_delete=models.PROTECT, related_name="permission_overrides"
    )
    permission = models.ForeignKey(Permission, on_delete=models.PROTECT, related_name="+")
    effect = models.CharField(max_length=8, choices=OverrideEffect.choices)
    reason = models.CharField(max_length=300)
    expires_at = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey("identity.Person", null=True, on_delete=models.PROTECT, related_name="+")
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "person_permission_overrides"
        indexes = [
            models.Index(fields=["person"]),
            models.Index(fields=["permission"]),
            models.Index(fields=["granted_by"]),
        ]
