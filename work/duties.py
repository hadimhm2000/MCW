"""General duties of a post (section 8.1): «وظایف من», «دیدم», supervisor editing within the branch.

A duty belongs to a post (or to one person of that post). Every edit raises its `version`; people of
the post must press «دیدم» again for the new version. The history of every edit is the activity log
(before/after of each version). Duties without «دیدم» are reported to the supervisor (team page and
the follow-up engine, kind `duty_ack`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Q

from core.activity import log_event, snapshot
from core.models import ActivityEvent, RecordStatus
from core.notifications import notify_many
from core.rls import system_context
from identity.models import Person
from org.access import acting_positions, can
from org.models import DutyAck, DutyFrequency, Position, PositionDuty, PositionPath
from work import routing

FIELDS = ["title", "description", "frequency", "needs_approval", "person_id", "status", "version"]


class DutyError(ValueError):
    pass


def _open_position_ids(person: Person) -> list[int]:
    return list(
        person.assignments.filter(routing._open_rows(), position__status="active").values_list(
            "position_id", flat=True
        )
    )


def my_duties(person: Person) -> list[PositionDuty]:
    """Active duties of the person's current posts (post-wide or for this person)."""
    return list(
        PositionDuty.objects.filter(
            position_id__in=_open_position_ids(person), status=RecordStatus.ACTIVE, deleted_at__isnull=True
        )
        .filter(Q(person__isnull=True) | Q(person=person))
        .select_related("position")
        .order_by("position_id", "frequency", "title")
    )


def acked_versions(person: Person, duties: list[PositionDuty]) -> set[tuple[int, int]]:
    return set(DutyAck.objects.filter(person=person, duty__in=duties).values_list("duty_id", "version"))


def needs_ack(person: Person, duty: PositionDuty) -> bool:
    return not DutyAck.objects.filter(duty=duty, person=person, version=duty.version).exists()


def acknowledge(person: Person, duty: PositionDuty) -> bool:
    """«دیدم» for the current version. Idempotent; returns True when it was new."""
    if duty.pk not in {d.pk for d in my_duties(person)}:
        raise DutyError("این وظیفه برای شما نیست.")
    with transaction.atomic():
        _, created = DutyAck.objects.get_or_create(duty=duty, person=person, version=duty.version)
        if created:
            log_event("duty.acknowledged", actor=person, obj=duty, after={"version": duty.version})
    return created


# --- supervisor: branch limits --------------------------------------------------------------------


def branch_position_ids(actor: Person) -> set[int]:
    """Posts strictly below the posts the actor holds (or covers as a delegate)."""
    own = [p.pk for p in acting_positions(actor)]
    return set(
        PositionPath.objects.filter(ancestor_id__in=own, depth__gte=1).values_list("descendant_id", flat=True)
    )


def can_manage(actor: Person, position: Position) -> bool:
    return can(actor, "duty.assign") and position.pk in branch_position_ids(actor)


def holders(duty: PositionDuty) -> list[Person]:
    if duty.person_id:
        return [duty.person] if duty.person and duty.person.status == "active" else []
    return routing.people_for_position(duty.position)


@dataclass
class DutyData:
    title: str
    description: str = ""
    frequency: str = DutyFrequency.NONE
    needs_approval: bool = False
    person: Person | None = None


def _clean(position: Position, data: DutyData) -> DutyData:
    data.title = data.title.strip()[:200]
    data.description = data.description.strip()[:2000]
    if not data.title:
        raise DutyError("عنوان وظیفه را بنویسید.")
    if data.frequency not in DutyFrequency.values:
        raise DutyError("تناوب نامعتبر است.")
    if data.person is not None and data.person.pk not in {
        p.pk for p in routing.people_for_position(position)
    }:
        raise DutyError("این فرد در این پست نیست.")
    return data


def save_duty(
    actor: Person, position: Position, data: DutyData, duty: PositionDuty | None = None
) -> PositionDuty:
    """Create a duty, or edit one (a new version). Only within the actor's branch."""
    if not can_manage(actor, position) or (duty is not None and duty.position_id != position.pk):
        raise DutyError("فقط برای پست‌های زیرمجموعه خودتان می‌توانید وظیفه تعیین کنید.")
    data = _clean(position, data)
    with system_context(), transaction.atomic():
        if duty is None:
            duty = PositionDuty.objects.create(
                position=position,
                person=data.person,
                title=data.title,
                description=data.description,
                frequency=data.frequency,
                needs_approval=data.needs_approval,
                set_by=actor,
            )
            log_event("duty.created", actor=actor, obj=duty, after=snapshot(duty, FIELDS))
        else:
            duty = PositionDuty.objects.select_for_update().get(pk=duty.pk)
            before = snapshot(duty, FIELDS)
            changed = (
                duty.title != data.title
                or duty.description != data.description
                or duty.frequency != data.frequency
                or duty.needs_approval != data.needs_approval
                or duty.person_id != (data.person.pk if data.person else None)
            )
            if not changed:
                return duty
            duty.title, duty.description = data.title, data.description
            duty.frequency, duty.needs_approval, duty.person = (
                data.frequency,
                data.needs_approval,
                data.person,
            )
            duty.version += 1
            duty.set_by = actor
            duty.save()
            log_event("duty.changed", actor=actor, obj=duty, before=before, after=snapshot(duty, FIELDS))
        notify_many(holders(duty), "duty.changed", ref=duty)
        return duty


def set_active(actor: Person, duty: PositionDuty, active: bool) -> PositionDuty:
    """Temporarily switch a duty off (or on again). Never deleted."""
    if not can_manage(actor, duty.position):
        raise DutyError("فقط برای پست‌های زیرمجموعه خودتان می‌توانید وظیفه را تغییر دهید.")
    with system_context(), transaction.atomic():
        duty = PositionDuty.objects.select_for_update().get(pk=duty.pk)
        status = RecordStatus.ACTIVE if active else RecordStatus.INACTIVE
        if duty.status == status:
            return duty
        before = snapshot(duty, FIELDS)
        duty.status = status
        if active:
            duty.version += 1  # people see it again and press «دیدم»
        duty.save(update_fields=["status", "version", "updated_at"])
        log_event(
            "duty.activated" if active else "duty.deactivated",
            actor=actor,
            obj=duty,
            before=before,
            after=snapshot(duty, FIELDS),
        )
        if active:
            notify_many(holders(duty), "duty.changed", ref=duty)
        return duty


def history(duty: PositionDuty) -> list[ActivityEvent]:
    return list(
        ActivityEvent.objects.filter(object_type="org.positionduty", object_id=str(duty.pk))
        .select_related("actor")
        .order_by("-at")
    )


# --- report ---------------------------------------------------------------------------------------


@dataclass
class Missing:
    duty: PositionDuty
    person: Person
    since: datetime


def unacknowledged(actor: Person) -> list[Missing]:
    """Duties of the actor's branch that someone has not acknowledged in their current version."""
    ids = branch_position_ids(actor)
    rows: list[Missing] = []
    duties = PositionDuty.objects.filter(
        position_id__in=ids, status=RecordStatus.ACTIVE, deleted_at__isnull=True
    ).select_related("position", "person")
    for duty in duties:
        acked = set(
            DutyAck.objects.filter(duty=duty, version=duty.version).values_list("person_id", flat=True)
        )
        for person in holders(duty):
            if person.pk not in acked:
                rows.append(Missing(duty, person, duty.updated_at))
    return rows


def team_positions(actor: Person) -> list[Position]:
    return list(
        Position.objects.filter(pk__in=branch_position_ids(actor), status="active")
        .select_related("unit")
        .order_by("unit__name", "title")
    )


def open_ack_pairs() -> list[tuple[PositionDuty, Person]]:
    """For the follow-up engine: every (duty, person) still waiting for «دیدم»."""
    pairs: list[tuple[PositionDuty, Person]] = []
    for duty in PositionDuty.objects.filter(
        status=RecordStatus.ACTIVE, deleted_at__isnull=True
    ).select_related("position", "person"):
        acked = set(
            DutyAck.objects.filter(duty=duty, version=duty.version).values_list("person_id", flat=True)
        )
        pairs.extend((duty, p) for p in holders(duty) if p.pk not in acked)
    return pairs
