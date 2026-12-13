"""Shift handover (section 12): «تحویل شیفت من», «تحویل دریافتی», supervisor review.

For every person on a shift post (`Position.is_shift_position`) with a shift (`Person.shift`), an
open handover exists for each running shift occurrence; it is due at the end of the shift. The follow-up
engine (shift.escalation, kinds `handover_submit` and `handover_read`) sends the reminders and records
delays. Every state change goes through HANDOVER_TRANSITIONS and writes an activity event.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.activity import log_event
from core.config import get_dict
from core.models import StoredFile
from core.notifications import notify, notify_many
from core.rls import system_context
from identity.linked import attach_people
from identity.models import Person
from org.models import PersonPosition, Position, Shift
from shift import schedule
from shift.models import (
    DelayRecord,
    Handover,
    HandoverItem,
    HandoverReceipt,
    HandoverSection,
    HandoverStatus,
    ItemSource,
)
from work import routing

HS = HandoverStatus
HANDOVER_TRANSITIONS: dict[str, frozenset[str]] = {
    HS.OPEN: frozenset({HS.LATE, HS.SUBMITTED}),
    HS.LATE: frozenset({HS.SUBMITTED}),
    HS.SUBMITTED: frozenset({HS.CONFIRMED}),
    HS.CONFIRMED: frozenset(),
}


class HandoverError(ValueError):
    pass


def check_transition(current: str, new: str) -> None:
    if new not in HANDOVER_TRANSITIONS.get(current, frozenset()):
        raise HandoverError(f"تحویل در وضعیت «{HS(current).label}» این تغییر را نمی‌پذیرد.")


def _set_status(h: Handover, new: str, actor: Person | None, **extra: object) -> None:
    check_transition(h.status, new)
    before = h.status
    h.status = new
    for key, value in extra.items():
        setattr(h, key, value)
    h.save()
    log_event(
        f"handover.{new}", actor=actor, obj=h, unit=h.unit, before={"status": before}, after={"status": new}
    )


# --- people and posts -----------------------------------------------------------------------------


def shift_supervisor_of(person: Person) -> Person | None:
    """The shift supervisor set on the person's post assignment, else the normal supervisor."""
    row = routing.primary_row(person)
    sup = row.shift_supervisor if row is not None and row.shift_supervisor_id else None
    if sup is not None and sup.status == "active":
        return sup
    return routing.first_person(routing.supervisor_of(person))


def shift_posts(person: Person) -> list[Position]:
    rows = PersonPosition.objects.filter(
        routing._open_rows(), person=person, position__is_shift_position=True, position__status="active"
    ).select_related("position", "position__unit")
    return [r.position for r in rows]


def _shift_workers() -> list[tuple[Person, Position]]:
    rows = PersonPosition.objects.filter(
        routing._open_rows(),
        position__is_shift_position=True,
        position__status="active",
        person__status="active",
        person__shift__isnull=False,
    ).select_related("person", "person__shift", "position", "position__unit")
    with system_context():
        return [(r.person, r.position) for r in rows]


# --- open handovers -------------------------------------------------------------------------------


def ensure_open(now: datetime | None = None, person: Person | None = None) -> int:
    """Create the open handover of every running shift occurrence; mark overdue ones «با تأخیر»."""
    now = now or timezone.now()
    created = 0
    with system_context(), transaction.atomic():
        for worker, post in _shift_workers():
            if person is not None and worker.pk != person.pk:
                continue
            shift = worker.shift
            if shift is None:
                continue
            occ = schedule.occurrence_at(shift, now)
            if occ is None:
                continue
            day, _start, end = occ
            h, was_created = Handover.objects.get_or_create(
                from_person=worker,
                position=post,
                shift=shift,
                shift_date=day,
                defaults={"unit": post.unit, "due_at": end},
            )
            if was_created:
                log_event("handover.opened", obj=h, unit=post.unit, after={"due_at": end})
                created += 1
        for h in Handover.objects.filter(status=HS.OPEN, due_at__lt=now):
            _set_status(h, HS.LATE, None)
    return created


def my_open(person: Person, now: datetime | None = None) -> list[Handover]:
    ensure_open(now, person)
    return list(
        Handover.objects.filter(from_person=person, status__in=(HS.OPEN, HS.LATE))
        .select_related("shift", "position", "unit")
        .order_by("due_at")
    )


# --- items ----------------------------------------------------------------------------------------


def _previous_open_items(h: Handover) -> list[HandoverItem]:
    """Open items of the last handover this person received for the same post."""
    last = (
        HandoverReceipt.objects.filter(to_person=h.from_person, handover__position=h.position)
        .exclude(handover=h)
        .order_by("-handover__due_at")
        .select_related("handover")
        .first()
    )
    if last is None:
        return []
    return list(HandoverItem.objects.filter(handover=last.handover, is_open=True))


def refresh_auto_items(h: Handover) -> None:
    """Fill the handover automatically: open referred tasks, unclosed requests, open items of the last shift."""
    from work.dashboard import OPEN_REQUEST
    from work.models import OPEN_TASK_STATUSES, Request, Task

    if h.status not in (HS.OPEN, HS.LATE):
        return
    with system_context(), transaction.atomic():
        have_tasks = set(h.items.exclude(task__isnull=True).values_list("task_id", flat=True))
        have_requests = set(h.items.exclude(request__isnull=True).values_list("request_id", flat=True))
        have_prev = set(
            h.items.exclude(previous_item__isnull=True).values_list("previous_item_id", flat=True)
        )
        tasks = Task.objects.filter(assigned_to=h.from_person, status__in=OPEN_TASK_STATUSES).exclude(
            pk__in=have_tasks
        )
        for task in tasks:
            HandoverItem.objects.create(handover=h, task=task, source=ItemSource.AUTO, text="")
        for req in Request.objects.filter(requester=h.from_person, status__in=OPEN_REQUEST).exclude(
            pk__in=have_requests
        ):
            HandoverItem.objects.create(
                handover=h, request=req, section=HandoverSection.OPEN_ISSUES, source=ItemSource.AUTO
            )
        for prev in _previous_open_items(h):
            if prev.pk in have_prev or (prev.task_id and prev.task_id in have_tasks):
                continue
            HandoverItem.objects.create(
                handover=h,
                previous_item=prev,
                task=prev.task,
                request=prev.request,
                section=prev.section,
                text=prev.text,
                voice_file=prev.voice_file,
                source=ItemSource.AUTO,
            )


def _editable(person: Person, h: Handover) -> None:
    h.refresh_from_db(fields=["status"])
    if h.from_person_id != person.pk:
        raise HandoverError("این تحویل مال شما نیست.")
    if h.status not in (HS.OPEN, HS.LATE):
        raise HandoverError("این تحویل ثبت شده و دیگر تغییر نمی‌کند.")


def save_item(
    person: Person,
    h: Handover,
    *,
    item: HandoverItem | None = None,
    section: str = HandoverSection.NOTES,
    text: str = "",
    voice: StoredFile | None = None,
    is_open: bool = True,
) -> HandoverItem:
    """Write a note (or a voice) on an item, or add a manual item."""
    _editable(person, h)
    if section not in HandoverSection.values:
        raise HandoverError("بخش نامعتبر است.")
    text = text.strip()[:2000]
    with system_context(), transaction.atomic():
        if item is None:
            if not text and voice is None:
                raise HandoverError("توضیح بنویسید یا صدا ضبط کنید.")
            item = HandoverItem.objects.create(
                handover=h,
                section=section,
                text=text,
                voice_file=voice,
                source=ItemSource.MANUAL,
                is_open=is_open,
            )
            log_event("handover.item_added", actor=person, obj=h, after={"item": item.pk, "section": section})
        else:
            if item.handover_id != h.pk:
                raise HandoverError("این مورد در این تحویل نیست.")
            item.section, item.text, item.is_open = section, text, is_open
            if voice is not None:
                item.voice_file = voice
            item.save()
            log_event("handover.item_noted", actor=person, obj=h, after={"item": item.pk, "open": is_open})
        return item


# --- submit and receive ---------------------------------------------------------------------------


def _occurrence_start(h: Handover) -> datetime:
    window = schedule.shift_window(h.shift, h.shift_date)
    return window[0] if window else h.due_at


def next_shift(h: Handover) -> tuple[list[Person], datetime | None]:
    """People of the next shift on the same post (else on the unit's shift posts) and when it starts."""
    after = _occurrence_start(h) + timedelta(minutes=1)

    def candidates(qs: Q) -> list[tuple[Person, Shift | None]]:
        rows = PersonPosition.objects.filter(
            routing._open_rows(), person__status="active", person__shift__isnull=False
        ).filter(qs)
        with system_context():  # the next shift is usually outside the sender's own scope
            return [(r.person, r.person.shift) for r in rows.select_related("person", "person__shift")]

    for scope in (Q(position=h.position), Q(position__unit=h.unit, position__is_shift_position=True)):
        best: datetime | None = None
        people: list[Person] = []
        for person, shift in candidates(scope):
            if person.pk == h.from_person_id or shift is None or shift.pk == h.shift_id:
                continue
            occ = schedule.next_occurrence(shift, after)
            if occ is None:
                continue
            if best is None or occ[1] < best:
                best, people = occ[1], [person]
            elif occ[1] == best and person.pk not in {p.pk for p in people}:
                people.append(person)
        if people:
            return people, best
    return [], None


def submit(
    person: Person,
    h: Handover,
    *,
    note: str = "",
    client_uuid: uuid.UUID | None = None,
    now: datetime | None = None,
) -> Handover:
    """«پایان شیفت». Idempotent (double press, offline resend with the same client_uuid)."""
    now = now or timezone.now()
    with system_context(), transaction.atomic():
        if client_uuid is not None:
            done = Handover.objects.filter(client_uuid=client_uuid).first()
            if done is not None:
                return done
        h = Handover.objects.select_for_update().get(pk=h.pk)
        if h.from_person_id != person.pk:
            raise HandoverError("این تحویل مال شما نیست.")
        if h.status in (HS.SUBMITTED, HS.CONFIRMED):
            return h
        refresh_auto_items(h)
        _set_status(
            h, HS.SUBMITTED, person, submitted_at=now, note=note.strip()[:2000], client_uuid=client_uuid
        )
        receivers, starts = next_shift(h)
        deadline = max(starts or now, now) + timedelta(
            minutes=int(get_dict("shift.reminders")["read_deadline_minutes"])
        )
        for receiver in receivers:
            HandoverReceipt.objects.get_or_create(
                handover=h, to_person=receiver, defaults={"due_at": deadline}
            )
        notify_many(receivers, "handover.submitted", ref=h)
        notify(shift_supervisor_of(person), "handover.submitted", ref=h)
        return h


def unread_receipts(person: Person) -> list[HandoverReceipt]:
    rows = list(
        HandoverReceipt.objects.filter(to_person=person, read_at__isnull=True)
        .select_related("handover", "handover__shift", "handover__position")
        .order_by("handover__due_at")
    )
    attach_people([r.handover for r in rows], "from_person")
    return rows


def read(person: Person, receipt: HandoverReceipt, now: datetime | None = None) -> HandoverReceipt:
    """«خوانده شد». The first reader takes over the open tasks of the handover (with their history)."""
    from work import flow

    now = now or timezone.now()
    with system_context(), transaction.atomic():
        receipt = HandoverReceipt.objects.select_for_update().select_related("handover").get(pk=receipt.pk)
        if receipt.to_person_id != person.pk:
            raise HandoverError("این تحویل برای شما نیست.")
        if receipt.read_at is not None:
            return receipt
        first = not HandoverReceipt.objects.filter(handover=receipt.handover, read_at__isnull=False).exists()
        receipt.read_at = now
        receipt.save(update_fields=["read_at"])
        h = receipt.handover
        log_event("handover.read", actor=person, obj=h, after={"receipt": receipt.pk})
        notify(h.from_person, "handover.read", ref=h)
        if first:
            for item in h.items.filter(is_open=True, task__isnull=False).select_related("task"):
                if item.task and item.task.assigned_to_id == h.from_person_id:
                    flow.handover_transfer(item.task, person, person)
        return receipt


# --- supervisor review ----------------------------------------------------------------------------


@dataclass
class ShiftGroup:
    unit_name: str
    shift: Shift
    shift_date: date
    handovers: list[Handover] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.handovers[0].unit_id}-{self.shift.pk}-{self.shift_date.isoformat()}"

    @property
    def missing(self) -> list[Handover]:
        return [h for h in self.handovers if h.status in (HS.OPEN, HS.LATE)]

    @property
    def can_confirm(self) -> bool:
        return any(h.status == HS.SUBMITTED for h in self.handovers)


def supervises(person: Person, h: Handover) -> bool:
    sup = shift_supervisor_of(h.from_person)
    if sup is not None and sup.pk == person.pk:
        return True
    return routing.acts_for(person, routing.supervisor_of(h.from_person))


def review_groups(person: Person, days: int = 3, now: datetime | None = None) -> list[ShiftGroup]:
    now = now or timezone.now()
    since = timezone.localtime(now).date() - timedelta(days=days)
    groups: dict[tuple[int, int, date], ShiftGroup] = {}
    rows = attach_people(
        Handover.objects.filter(shift_date__gte=since)
        .select_related("shift", "unit", "position")
        .order_by("-shift_date", "shift_id"),
        "from_person",
        "supervisor_confirmed_by",
    )
    rows.sort(key=lambda h: (-h.shift_date.toordinal(), h.shift_id, h.from_person.last_name))
    for h in rows:
        if not supervises(person, h):
            continue
        key = (h.unit_id, h.shift_id, h.shift_date)
        if key not in groups:
            groups[key] = ShiftGroup(h.unit.name, h.shift, h.shift_date)
        groups[key].handovers.append(h)
    return list(groups.values())


def confirm_group(person: Person, unit_id: int, shift_id: int, shift_date: date) -> int:
    """The shift supervisor approves the whole-shift handover form (all submitted handovers)."""
    done = 0
    with system_context(), transaction.atomic():
        rows = Handover.objects.select_for_update().filter(
            unit_id=unit_id, shift_id=shift_id, shift_date=shift_date, status=HS.SUBMITTED
        )
        for h in rows:
            if not supervises(person, h):
                continue
            _set_status(
                h,
                HS.CONFIRMED,
                person,
                supervisor_confirmed_by=person,
                supervisor_confirmed_at=timezone.now(),
            )
            notify(h.from_person, "handover.confirmed", ref=h)
            done += 1
    if not done:
        raise HandoverError("تحویل ثبت‌شده‌ای برای تأیید نیست.")
    return done


def can_see(person: Person, h: Handover) -> bool:
    return (
        h.from_person_id == person.pk or h.receipts.filter(to_person=person).exists() or supervises(person, h)
    )


def my_delays(person: Person) -> list[DelayRecord]:
    return list(DelayRecord.objects.filter(person=person).order_by("-due_at")[:200])
