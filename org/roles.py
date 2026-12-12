"""Role editing, the "new role" wizard save, and delegation rules (sections 3.3, 3.4, 3.5, 3.7).

Every function runs in one transaction and writes activity events through org.services.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.activity import log_event
from core.models import RecordStatus
from org import services
from org.access import acting_positions, clear_cache, effective_permissions
from org.models import (
    Delegation,
    PermissionTemplate,
    PersonPosition,
    Position,
    PositionDuty,
    PositionLevel,
    TemplatePermission,
    Unit,
    UnitKind,
)
from org.services import OrgError

if TYPE_CHECKING:
    from identity.models import Person

MAX_NEW_UPSTREAMS = 2
DELEGATING_LEVELS = {PositionLevel.CEO, PositionLevel.MANAGER, PositionLevel.HEAD, PositionLevel.SUPERVISOR}


# --- permission ceiling (section 3.5) ---------------------------------------------------


def is_admin(person: Person | None) -> bool:
    return person is not None and any(p.template.code == "admin" for p in acting_positions(person))


def template_permissions(template: PermissionTemplate) -> set[str]:
    return set(TemplatePermission.objects.filter(template=template).values_list("permission__key", flat=True))


def check_ceiling(actor: Person | None, template: PermissionTemplate) -> None:
    """Nobody may give a post more than they have; sensitive permissions only by the admin.

    `actor=None` is the trusted system (setup, starter packs). The admin builds the structure
    and is therefore not limited by their own (non-operational) permissions.
    """
    if actor is None or is_admin(actor):
        return
    perms = template_permissions(template)
    sensitive = set(
        TemplatePermission.objects.filter(template=template, permission__sensitive=True).values_list(
            "permission__key", flat=True
        )
    )
    if sensitive:
        raise OrgError("این قالب اجازه‌های حساس دارد و فقط ادمین می‌تواند آن را بدهد.")
    missing = perms - set(effective_permissions(actor))
    if missing:
        raise OrgError("نمی‌توانید بیشتر از دسترسی خودتان به پست بدهید (سقف دسترسی).")


def allowed_templates(actor: Person | None) -> list[tuple[PermissionTemplate, bool]]:
    """All active templates with a flag: may this actor give it?"""
    result = []
    for tpl in PermissionTemplate.objects.filter(status="active").order_by("id"):
        try:
            check_ceiling(actor, tpl)
            ok = True
        except OrgError:
            ok = False
        result.append((tpl, ok))
    return result


# --- duties -------------------------------------------------------------------------------


def active_duties(position: Position) -> list[str]:
    return list(
        PositionDuty.objects.filter(
            position=position, person__isnull=True, status="active", deleted_at__isnull=True
        )
        .order_by("id")
        .values_list("title", flat=True)
    )


def set_duties(*, actor: Person | None, position: Position, titles: list[str]) -> bool:
    """Replace the general duties of a post. Removed duties become inactive (never deleted)."""
    wanted = [t.strip()[:200] for t in titles if t.strip()]
    current = {
        d.title: d
        for d in PositionDuty.objects.filter(
            position=position, person__isnull=True, status="active", deleted_at__isnull=True
        )
    }
    before = list(current)
    now = timezone.now()
    for title, duty in current.items():
        if title not in wanted:
            duty.status, duty.deleted_at = RecordStatus.INACTIVE, now
            duty.save(update_fields=["status", "deleted_at", "updated_at"])
    for title in wanted:
        if title not in current:
            PositionDuty.objects.create(position=position, title=title, set_by=actor)
    if before != wanted:
        log_event(
            "position.duties_changed",
            actor=actor,
            obj=position,
            before={"duties": before},
            after={"duties": wanted},
        )
        return True
    return False


# --- edit role (section 3.3) ------------------------------------------------------------------


@dataclass
class RoleEdit:
    title: str
    level: str
    parent_id: int | None
    template_id: int
    duties: list[str]
    home_buttons: list[str]
    is_shift_position: bool
    is_complete: bool


@transaction.atomic
def edit_role(*, actor: Person | None, position: Position, data: RoleEdit) -> Position:
    position = Position.objects.select_for_update().get(pk=position.pk)
    if not position.is_active:
        raise OrgError("پست غیرفعال را نمی‌توان ویرایش کرد؛ ابتدا آن را فعال کنید.")
    if data.level not in PositionLevel.values:
        raise OrgError("سطح نامعتبر است.")
    if data.template_id != position.template_id:
        check_ceiling(actor, PermissionTemplate.objects.get(pk=data.template_id, status="active"))
    if not position.is_board and data.parent_id != position.parent_position_id:
        if data.parent_id is None:
            raise OrgError("هر پست به‌جز هیئت مدیره باید بالادست داشته باشد.")
        new_parent = Position.objects.get(pk=data.parent_id)
        position = services.move_position(actor=actor, position=position, new_parent=new_parent)
    position = services.update_position(
        actor=actor,
        position=position,
        title=data.title,
        level=data.level,
        template_id=data.template_id,
        home_buttons=[b for b in data.home_buttons if b],
        is_shift_position=data.is_shift_position,
        is_complete=data.is_complete,
    )
    set_duties(actor=actor, position=position, titles=data.duties)
    return position


@transaction.atomic
def reactivate_role(*, actor: Person | None, position: Position) -> Position:
    position = Position.objects.select_for_update().get(pk=position.pk)
    if position.is_active:
        return position
    parent = position.parent_position
    if parent is not None and not parent.is_active:
        raise OrgError("بالادست این پست غیرفعال است؛ ابتدا بالادست را فعال کنید.")
    before = {"status": position.status}
    position.status, position.deleted_at = RecordStatus.ACTIVE, None
    position.save(update_fields=["status", "deleted_at", "updated_at"])
    log_event(
        "position.reactivated", actor=actor, obj=position, before=before, after={"status": position.status}
    )
    return position


# --- new role wizard save (section 3.4) -------------------------------------------------------


@dataclass
class NewUpstream:
    title: str
    level: str


@dataclass
class NewRole:
    title: str
    level: str
    parent_id: int  # existing post: parent of the top-most new upstream, or of the role itself
    new_branch: bool = False
    template_id: int | None = None
    duties: list[str] = field(default_factory=list)
    home_buttons: list[str] = field(default_factory=list)
    is_shift_position: bool = False
    person_ids: list[int] = field(default_factory=list)
    # nearest first: new_upstreams[0] is the direct upstream of the new role
    new_upstreams: list[NewUpstream] = field(default_factory=list)


def _default_template(level: str) -> PermissionTemplate:
    code = {
        PositionLevel.MANAGER: "manager",
        PositionLevel.HEAD: "head",
        PositionLevel.SUPERVISOR: "supervisor",
        PositionLevel.EXPERT: "expert",
        PositionLevel.CEO: "upstream",
    }.get(PositionLevel(level), "executive")
    return PermissionTemplate.objects.get(code=code)


@transaction.atomic
def create_role(*, actor: Person | None, spec: NewRole) -> list[Position]:
    """Create the new role and its new upstream posts together: all or nothing.

    Returns the created posts, top-most first.
    """
    if len(spec.new_upstreams) > MAX_NEW_UPSTREAMS:
        raise OrgError("حداکثر دو سطح بالادست تازه را می‌توان همزمان ساخت.")
    anchor = Position.objects.select_related("unit").get(pk=spec.parent_id)
    if not anchor.is_active:
        raise OrgError("بالادست انتخاب‌شده غیرفعال است.")
    if spec.template_id is None:
        raise OrgError("قالب دسترسی را انتخاب کنید.")
    template = PermissionTemplate.objects.get(pk=spec.template_id, status="active")
    check_ceiling(actor, template)

    created: list[Position] = []
    parent = anchor
    for up in reversed(spec.new_upstreams):  # top-most first
        if up.level not in PositionLevel.values:
            raise OrgError("سطح بالادست تازه نامعتبر است.")
        up_template = _default_template(up.level)
        check_ceiling(actor, up_template)
        parent = services.create_position(
            actor=actor,
            unit=parent.unit,
            title=up.title,
            level=up.level,
            template_id=up_template.pk,
            parent=parent,
            is_complete=False,  # "ناقص" until the admin completes it
        )
        created.append(parent)

    if spec.level not in PositionLevel.values:
        raise OrgError("سطح نامعتبر است.")
    unit: Unit = parent.unit
    if spec.new_branch:
        unit = services.create_unit(
            actor=actor, name=spec.title.strip(), kind=UnitKind.UNIT, parent=parent.unit
        )
    role = services.create_position(
        actor=actor,
        unit=unit,
        title=spec.title,
        level=spec.level,
        template_id=template.pk,
        parent=parent,
        is_shift_position=spec.is_shift_position,
        home_buttons=[b for b in spec.home_buttons if b],
    )
    created.append(role)
    set_duties(actor=actor, position=role, titles=spec.duties)
    for person_id in spec.person_ids:
        assign_person(actor=actor, person_id=person_id, position=role)
    return created


# --- people on posts: multi-post (section 3.7) ------------------------------------------------


@transaction.atomic
def assign_person(*, actor: Person | None, person_id: int, position: Position) -> PersonPosition:
    """Add a post to a person. A person may hold several posts; the first one is primary."""
    from identity.models import Person as PersonModel

    person = PersonModel.objects.get(pk=person_id)
    if not person.is_active:
        raise OrgError("فرد انتخاب‌شده فعال نیست.")
    today = timezone.localdate()
    open_rows = PersonPosition.objects.filter(person=person).filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=today)
    )
    if open_rows.filter(position=position).exists():
        raise OrgError("این فرد همین حالا این پست را دارد.")
    row = PersonPosition.objects.create(person=person, position=position, is_primary=not open_rows.exists())
    log_event(
        "person.position_assigned",
        actor=actor,
        obj=person,
        unit=position.unit,
        after={"position": position.pk, "is_primary": row.is_primary},
    )
    clear_cache(person)
    return row


# --- delegation / substitute (section 3.7) ----------------------------------------------------


def can_delegate(actor: Person, position: Position) -> bool:
    """Supervisors and managers set a substitute for their own post; org editors for any post."""
    from org.access import can

    if can(actor, "org.edit"):
        return True
    held = PersonPosition.objects.filter(person=actor, position=position, ends_on__isnull=True).exists()
    return held and position.level in DELEGATING_LEVELS


@transaction.atomic
def set_delegation(
    *, actor: Person, position: Position, delegate: Person, from_at: datetime, to_at: datetime
) -> Delegation:
    if not can_delegate(actor, position):
        raise OrgError("شما نمی‌توانید برای این پست جانشین تعیین کنید.")
    if to_at <= from_at:
        raise OrgError("پایان بازه باید بعد از شروع آن باشد.")
    if not delegate.is_active:
        raise OrgError("جانشین باید فرد فعال باشد.")
    if PersonPosition.objects.filter(person=delegate, position=position, ends_on__isnull=True).exists():
        raise OrgError("جانشین نمی‌تواند خودِ دارنده این پست باشد.")
    overlap = Delegation.objects.filter(
        position=position, revoked_at__isnull=True, from_at__lt=to_at, to_at__gt=from_at
    ).exists()
    if overlap:
        raise OrgError("در این بازه برای این پست جانشین دیگری تعیین شده است.")
    delegation = Delegation.objects.create(
        position=position, delegate_person=delegate, from_at=from_at, to_at=to_at, set_by=actor
    )
    log_event(
        "delegation.created",
        actor=actor,
        obj=delegation,
        unit=position.unit,
        after={
            "position": position.pk,
            "delegate": delegate.pk,
            "from": from_at.isoformat(),
            "to": to_at.isoformat(),
        },
    )
    clear_cache(delegate)
    return delegation


@transaction.atomic
def revoke_delegation(*, actor: Person, delegation: Delegation) -> Delegation:
    if not can_delegate(actor, delegation.position):
        raise OrgError("شما نمی‌توانید این جانشینی را لغو کنید.")
    if delegation.revoked_at is None:
        delegation.revoked_at = timezone.now()
        delegation.save(update_fields=["revoked_at", "updated_at"])
        log_event(
            "delegation.revoked",
            actor=actor,
            obj=delegation,
            after={"revoked_at": delegation.revoked_at.isoformat()},
        )
    return delegation


def responsible_people(position: Position, at: datetime | None = None) -> list[Any]:
    """Who receives work for a post now: the active substitute, else the holders,
    else the next upstream (so nothing gets stuck). Used by phase 2 routing."""
    from identity.models import Person as PersonModel

    at = at or timezone.now()
    today = timezone.localdate(at)
    node: Position | None = position
    while node is not None:
        delegate_ids = Delegation.objects.filter(
            position=node, revoked_at__isnull=True, from_at__lte=at, to_at__gt=at
        ).values_list("delegate_person_id", flat=True)
        delegates = list(PersonModel.objects.filter(pk__in=delegate_ids, status="active"))
        if delegates:
            return delegates
        holders = list(
            PersonModel.objects.filter(
                status="active",
                assignments__position=node,
                assignments__starts_on__lte=today,
            )
            .filter(Q(assignments__ends_on__isnull=True) | Q(assignments__ends_on__gte=today))
            .distinct()
        )
        if holders:
            return holders
        node = node.parent_position if node.parent_position_id else None
    return []
