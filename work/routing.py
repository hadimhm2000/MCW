"""Who decides and who follows up: supervisor, delegate, next upstream (sections 3.7, 7.1, 12.3).

The supervisor of a person is the direct upstream in the tree: a person-level `reports_to`
override, otherwise whoever is responsible for the parent post now (its active delegate or its
holders; an empty post passes the job up the tree so nothing gets stuck).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Q
from django.utils import timezone

from core.rls import trusted_read
from identity.models import Person, PersonStatus
from org.access import acting_positions
from org.models import Delegation, PersonPosition, Position

if TYPE_CHECKING:
    from datetime import datetime


def _open_rows() -> Q:
    today = timezone.localdate()
    return Q(starts_on__lte=today) & (Q(ends_on__isnull=True) | Q(ends_on__gte=today))


@trusted_read
def primary_row(person: Person) -> PersonPosition | None:
    return (
        PersonPosition.objects.filter(_open_rows(), person=person, position__status="active")
        .select_related("position", "position__unit", "reports_to")
        .order_by("-is_primary", "id")
        .first()
    )


def primary_position(person: Person) -> Position | None:
    row = primary_row(person)
    return row.position if row else None


@trusted_read
def people_for_position(position: Position, at: datetime | None = None) -> list[Person]:
    """Active delegates and holders of one post now (both may act for it)."""
    at = at or timezone.now()
    today = timezone.localdate(at)
    delegate_ids = Delegation.objects.filter(
        position=position, revoked_at__isnull=True, from_at__lte=at, to_at__gt=at
    ).values_list("delegate_person_id", flat=True)
    holder_ids = PersonPosition.objects.filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=today), position=position, starts_on__lte=today
    ).values_list("person_id", flat=True)
    return list(
        Person.objects.filter(
            Q(pk__in=delegate_ids) | Q(pk__in=holder_ids), status=PersonStatus.ACTIVE, deleted_at__isnull=True
        ).order_by("id")
    )


@trusted_read
def responsible_position(position: Position | None) -> Position | None:
    """The first post from `position` upward that has someone to act for it now."""
    node = position
    while node is not None:
        if node.status == "active" and people_for_position(node):
            return node
        node = node.parent_position if node.parent_position_id else None
    return None


@dataclass(frozen=True)
class Approver:
    """Who decides for someone: a post (holder or delegate) or a specific person (override)."""

    position: Position | None
    person: Person | None

    @property
    def people(self) -> list[Person]:
        if self.person is not None:
            return [self.person]
        return people_for_position(self.position) if self.position else []


@trusted_read
def supervisor_of(person: Person) -> Approver:
    """Direct upstream of `person` (also when `person` is a supervisor: then it is his/her own upstream)."""
    row = primary_row(person)
    if row is None:
        return Approver(None, None)
    if row.reports_to_id and row.reports_to and row.reports_to.status == PersonStatus.ACTIVE:
        return Approver(None, row.reports_to)
    return Approver(responsible_position(row.position.parent_position), None)


def first_person(approver: Approver) -> Person | None:
    people = approver.people
    return people[0] if people else None


def acts_for(person: Person, approver: Approver) -> bool:
    if approver.person is not None and approver.person.pk == person.pk:
        return True
    if approver.position is None:
        return False
    return any(p.pk == approver.position.pk for p in acting_positions(person))


@trusted_read
def next_superior(person: Person) -> Person | None:
    """The upstream of someone's supervisor (one rung up the ladder)."""
    sup = first_person(supervisor_of(person))
    if sup is None:
        return None
    above = first_person(supervisor_of(sup))
    return above if above and above.pk != person.pk else None


@trusted_read
def unit_head(person: Person) -> Person | None:
    """The head of the person's unit: highest active post of the same unit with someone in it."""
    row = primary_row(person)
    if row is None:
        return None
    unit_id = row.position.unit_id
    node: Position | None = row.position
    best: Person | None = None
    while node is not None and node.unit_id == unit_id:
        if node.pk != row.position.pk:
            people = people_for_position(node)
            if people:
                best = people[0]
        node = node.parent_position if node.parent_position_id else None
    return best or next_superior(person)


@trusted_read
def unit_members(unit_id: int) -> list[tuple[Person, Position]]:
    """Active people with an open assignment in a unit (or its sub-units), with their post."""
    from org.models import Unit

    unit_ids = {unit_id}
    frontier = [unit_id]
    while frontier:
        children = list(
            Unit.objects.filter(parent_id__in=frontier, status="active").values_list("pk", flat=True)
        )
        frontier = [c for c in children if c not in unit_ids]
        unit_ids.update(frontier)
    rows = (
        PersonPosition.objects.filter(
            _open_rows(), position__unit_id__in=unit_ids, position__status="active", person__status="active"
        )
        .select_related("person", "position")
        .order_by("position__sort_order", "position_id", "person__last_name")
    )
    seen: set[int] = set()
    result = []
    for row in rows:
        if row.person_id in seen:
            continue
        seen.add(row.person_id)
        result.append((row.person, row.position))
    return result
