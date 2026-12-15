"""«همکاران من» (section 8.3): a personal shortcut list.

- People of my own unit are in the list automatically (no request needed).
- Someone from another unit is added only after my supervisor AND the other person's supervisor approve.
- A request starts from search, or from a one-time link/QR of the person (phase 1 invite links).
- Being a colleague gives NO extra access to private data: it is only a shortcut (message, referral).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.activity import log_event, snapshot
from core.config import get_setting
from core.notifications import notify, notify_many
from core.rls import system_context, trusted_read
from identity.linked import attach_people
from identity.models import InviteLink, InviteRequest, Person
from org.models import Position
from work import routing
from work.models import Colleague, ColleagueStatus

FIELDS = ["status", "approved_by_id", "other_approved_by_id"]


class ColleagueError(ValueError):
    pass


def unit_of(person: Person) -> int | None:
    row = routing.primary_row(person)
    return row.position.unit_id if row else None


@trusted_read
def same_unit(unit_id: int) -> list[tuple[Person, Position]]:
    """People with an open post in exactly this unit (not its sub-units)."""
    from org.models import PersonPosition

    rows = (
        PersonPosition.objects.filter(
            routing._open_rows(),
            position__unit_id=unit_id,
            position__status="active",
            person__status="active",
        )
        .select_related("person", "position")
        .order_by("position__sort_order", "person__last_name")
    )
    seen: set[int] = set()
    result = []
    for row in rows:
        if row.person_id not in seen:
            seen.add(row.person_id)
            result.append((row.person, row.position))
    return result


@dataclass
class Entry:
    person: Person
    post: Position | None
    auto: bool  # same unit


def my_colleagues(person: Person) -> list[Entry]:
    entries: dict[int, Entry] = {}
    unit_id = unit_of(person)
    if unit_id is not None:
        for other, post in same_unit(unit_id):
            if other.pk != person.pk and other.pk not in entries:
                entries[other.pk] = Entry(other, post, True)
    rows = Colleague.objects.filter(status=ColleagueStatus.APPROVED).filter(
        Q(person=person) | Q(colleague=person)
    )
    for row in attach_people(rows, "person", "colleague"):
        other = row.colleague if row.person_id == person.pk else row.person
        if other.pk not in entries and other.status == "active":
            entries[other.pk] = Entry(other, routing.primary_position(other), False)
    return sorted(entries.values(), key=lambda e: (not e.auto, e.person.first_name, e.person.last_name))


def is_colleague(person: Person, other: Person) -> bool:
    return any(e.person.pk == other.pk for e in my_colleagues(person))


def _side_approvers(person: Person) -> list[Person]:
    return routing.supervisor_of(person).people


def request(person: Person, other: Person, via_link: InviteLink | None = None) -> Colleague:
    """Ask to add `other` (another unit). Idempotent while a request is open."""
    if other.pk == person.pk:
        raise ColleagueError("نمی‌توانید خودتان را اضافه کنید.")
    if other.status != "active":
        raise ColleagueError("این فرد فعال نیست.")
    if unit_of(person) is not None and unit_of(person) == unit_of(other):
        raise ColleagueError("هم‌واحدی‌ها خودکار در فهرست همکاران شما هستند.")
    with system_context(), transaction.atomic():
        row = (
            Colleague.objects.select_for_update()
            .filter(Q(person=person, colleague=other) | Q(person=other, colleague=person))
            .first()
        )
        if row is not None and row.status in (ColleagueStatus.PENDING, ColleagueStatus.APPROVED):
            return row
        both = bool(get_setting("colleague.other_side_approval"))
        if row is None:
            row = Colleague.objects.create(
                person=person, colleague=other, needs_other_approval=both, via_link=via_link
            )
            log_event("colleague.requested", actor=person, obj=row, after={"colleague": other.pk})
        else:  # asked again after a rejection
            before = snapshot(row, FIELDS)
            row.person, row.colleague = person, other
            row.status, row.approved_by, row.other_approved_by = ColleagueStatus.PENDING, None, None
            row.needs_other_approval, row.via_link, row.decided_at = both, via_link, None
            row.save()
            log_event(
                "colleague.requested", actor=person, obj=row, before=before, after=snapshot(row, FIELDS)
            )
        approvers = _side_approvers(person) + (_side_approvers(other) if both else [])
        if not approvers:
            raise ColleagueError("سرپرستی برای تأیید پیدا نشد.")
        notify_many(approvers, "colleague.request", ref=row)
        return row


def from_invite(link: InviteLink, person: Person, invite_request: InviteRequest | None) -> None:
    """Somebody used my «افزودن همکار» link: it becomes a request between the link's owner and him/her."""
    try:
        request(link.created_by, person, via_link=link)
    except ColleagueError:
        if invite_request is not None:
            InviteRequest.objects.filter(pk=invite_request.pk).update(
                status="skipped", decided_at=timezone.now()
            )


def sides_for(approver: Person, row: Colleague) -> list[str]:
    """Which approvals this person may give on the row: 'own' (requester side) and/or 'other'."""
    sides = []
    if row.approved_by_id is None and routing.acts_for(approver, routing.supervisor_of(row.person)):
        sides.append("own")
    if (
        row.needs_other_approval
        and row.other_approved_by_id is None
        and routing.acts_for(approver, routing.supervisor_of(row.colleague))
    ):
        sides.append("other")
    return sides


def pending_for(approver: Person) -> list[Colleague]:
    rows = attach_people(Colleague.objects.filter(status=ColleagueStatus.PENDING), "person", "colleague")
    return [r for r in rows if sides_for(approver, r)]


def decide(approver: Person, row: Colleague, approve: bool) -> Colleague:
    with system_context(), transaction.atomic():
        row = Colleague.objects.select_for_update().select_related("person", "colleague").get(pk=row.pk)
        if row.status != ColleagueStatus.PENDING:
            return row  # double press
        sides = sides_for(approver, row)
        if not sides:
            raise ColleagueError("شما سرپرست هیچ‌یک از دو طرف نیستید.")
        before = snapshot(row, FIELDS)
        now = timezone.now()
        if not approve:
            row.status, row.decided_at = ColleagueStatus.REJECTED, now
            row.save()
            log_event(
                "colleague.rejected", actor=approver, obj=row, before=before, after=snapshot(row, FIELDS)
            )
            notify_many([row.person, row.colleague], "colleague.rejected", ref=row)
            _close_invite(row, "rejected", approver)
            return row
        if "own" in sides:
            row.approved_by = approver
        if "other" in sides:
            row.other_approved_by = approver
        if row.approved_by_id and (row.other_approved_by_id or not row.needs_other_approval):
            row.status, row.decided_at = ColleagueStatus.APPROVED, now
        row.save()
        log_event("colleague.approval", actor=approver, obj=row, before=before, after=snapshot(row, FIELDS))
        if row.status == ColleagueStatus.APPROVED:
            notify(row.person, "colleague.approved", ref=row)
            notify(row.colleague, "colleague.approved", ref=row)
            _close_invite(row, "approved", approver)
        return row


def _close_invite(row: Colleague, status: str, by: Person) -> None:
    if row.via_link_id:
        InviteRequest.objects.filter(link_id=row.via_link_id, status="pending").update(
            status=status, decided_at=timezone.now(), decided_by=by
        )


def settle(person: Person) -> None:
    """Requests made while both sides had to approve: once only the requester's side is needed
    (setting colleague.other_side_approval off), an approval already given completes them."""
    if get_setting("colleague.other_side_approval"):
        return
    with system_context(), transaction.atomic():
        rows = Colleague.objects.select_for_update().filter(
            Q(person=person) | Q(colleague=person),
            status=ColleagueStatus.PENDING,
            approved_by__isnull=False,
            needs_other_approval=True,
        )
        for row in rows:
            before = snapshot(row, FIELDS)
            row.needs_other_approval = False
            row.status, row.decided_at = ColleagueStatus.APPROVED, timezone.now()
            row.save()
            log_event("colleague.approval", actor=None, obj=row, before=before, after=snapshot(row, FIELDS))
            notify(row.person, "colleague.approved", ref=row)
            notify(row.colleague, "colleague.approved", ref=row)
            if row.approved_by is not None:
                _close_invite(row, "approved", row.approved_by)


def my_requests(person: Person) -> list[Colleague]:
    return attach_people(
        Colleague.objects.filter(
            Q(person=person) | Q(colleague=person), status=ColleagueStatus.PENDING
        ).order_by("-created_at"),
        "person",
        "colleague",
    )
