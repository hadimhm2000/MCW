"""Request and task lifecycle (sections 7.1-7.3): explicit state machines with allowed-transition
tables. Every transition checks permission, changes the rows, writes an activity event and creates
notifications in ONE transaction. Illegal transitions raise FlowError.

Python decides who may act; the writes then run in the trusted system context (RLS still filters
everything people read).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.config import get_int
from core.notifications import notify, notify_many
from core.rls import system_context
from org.access import can
from work import routing
from work.models import (
    OPEN_TASK_STATUSES,
    PRIORITY_ORDER,
    Attachment,
    DeclineReason,
    Priority,
    Request,
    RequestStatus,
    RequestType,
    RoleLabel,
    Task,
    TaskStatus,
    TaskTransfer,
    TypeAction,
)
from work.request_types import due_hours_for

if TYPE_CHECKING:
    from datetime import datetime

    from core.models import StoredFile
    from identity.models import Person


class FlowError(ValueError):
    """A Persian message for the user; nothing was changed."""


RS = RequestStatus
TS = TaskStatus

REQUEST_TRANSITIONS: dict[str, frozenset[str]] = {
    RS.SUBMITTED: frozenset({RS.APPROVED, RS.REJECTED, RS.CANCELLED}),
    RS.REJECTED: frozenset({RS.SUBMITTED, RS.CANCELLED}),
    RS.APPROVED: frozenset({RS.ASSIGNED}),
    RS.ASSIGNED: frozenset({RS.SEEN, RS.IN_PROGRESS, RS.RETURNED, RS.DONE}),
    RS.SEEN: frozenset({RS.ASSIGNED, RS.IN_PROGRESS, RS.RETURNED, RS.DONE}),
    RS.IN_PROGRESS: frozenset({RS.ASSIGNED, RS.SEEN, RS.RETURNED, RS.DONE}),
    RS.RETURNED: frozenset({RS.ASSIGNED, RS.SEEN, RS.IN_PROGRESS, RS.DONE}),
    RS.DONE: frozenset({RS.CLOSED, RS.ASSIGNED, RS.IN_PROGRESS, RS.SEEN, RS.RETURNED}),
    RS.CLOSED: frozenset(),
    RS.CANCELLED: frozenset(),
}

TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    TS.ASSIGNED: frozenset({TS.SEEN, TS.DECLINED}),
    TS.SEEN: frozenset({TS.IN_PROGRESS, TS.DECLINED, TS.DONE}),
    TS.IN_PROGRESS: frozenset({TS.DECLINED, TS.DONE}),
    TS.DECLINED: frozenset({TS.ASSIGNED}),
    TS.DONE: frozenset({TS.CLOSED, TS.ASSIGNED}),
    TS.CLOSED: frozenset(),
}


def check_request_transition(current: str, new: str) -> None:
    if new not in REQUEST_TRANSITIONS.get(current, frozenset()):
        raise FlowError(f"این کار در وضعیت «{RS(current).label}» ممکن نیست.")


def check_task_transition(current: str, new: str) -> None:
    if new not in TASK_TRANSITIONS.get(current, frozenset()):
        raise FlowError(f"این کار در وضعیت «{TS(current).label}» ممکن نیست.")


def _set_request_status(req: Request, new: str, actor: Person | None, **extra: Any) -> None:
    if req.status == new:
        return
    check_request_transition(req.status, new)
    before = req.status
    req.status = new
    for key, value in extra.items():
        setattr(req, key, value)
    req.save()
    log_event(
        f"request.{new}",
        actor=actor,
        obj=req,
        unit=req.unit,
        before={"status": before},
        after={"status": new},
    )


def _set_task_status(task: Task, new: str, actor: Person | None, **extra: Any) -> None:
    check_task_transition(task.status, new)
    before = task.status
    task.status = new
    for key, value in extra.items():
        setattr(task, key, value)
    task.save()
    log_event(
        f"task.{new}",
        actor=actor,
        obj=task,
        before={"status": before},
        after={"status": new, "assigned_to": task.assigned_to_id},
    )


def approver_of(req: Request) -> routing.Approver:
    return routing.Approver(req.approval_position, req.approval_person)


def _lock_request(pk: int) -> Request:
    return Request.objects.select_for_update(of=("self",)).select_related("type", "requester").get(pk=pk)


def _lock_task(pk: int) -> Task:
    return Task.objects.select_for_update(of=("self",)).select_related("request", "request__type").get(pk=pk)


def _attach(owner: Any, files: list[StoredFile], actor: Person) -> None:
    for stored in files:
        Attachment.objects.create(
            owner_type=owner._meta.label_lower, owner_id=owner.pk, file=stored, added_by=actor
        )


# --- submit -----------------------------------------------------------------------------------------


@dataclass
class NewRequest:
    rtype: RequestType
    place: str = ""
    description: str = ""
    priority: str = Priority.NORMAL
    files: list[StoredFile] = field(default_factory=list)
    client_uuid: uuid.UUID | None = None


def submit(person: Person, data: NewRequest, *, now: datetime | None = None) -> Request:
    """Create a request. Idempotent on client_uuid (an offline resend returns the same row)."""
    if not can(person, "request.create"):
        raise FlowError("شما اجازه ثبت درخواست ندارید.")
    if data.rtype.status != "active" or data.rtype.action != TypeAction.REQUEST:
        raise FlowError("این نوع درخواست فعال نیست.")
    if data.priority not in Priority.values:
        raise FlowError("اولویت نامعتبر است.")
    now = now or timezone.now()
    with system_context(), transaction.atomic():
        if data.client_uuid:
            existing = Request.objects.filter(client_uuid=data.client_uuid).first()
            if existing is not None:
                if existing.requester_id != person.pk:
                    raise FlowError("این شناسه ارسال قبلاً استفاده شده است.")
                return existing
        row = routing.primary_row(person)
        approver = routing.supervisor_of(person)
        req = Request.objects.create(
            client_uuid=data.client_uuid,
            type=data.rtype,
            requester=person,
            requester_position=row.position if row else None,
            unit=row.position.unit if row else None,
            place_text=data.place.strip()[:200],
            priority=data.priority,
            description=data.description.strip()[:2000],
            approval_position=approver.position,
            approval_person=approver.person,
            due_at=now + timedelta(hours=due_hours_for(data.rtype, data.priority)),
        )
        _attach(req, data.files, person)
        log_event(
            "request.submitted",
            actor=person,
            obj=req,
            unit=req.unit,
            after={"type": data.rtype.code, "priority": data.priority, "files": len(data.files)},
        )
        if data.rtype.needs_supervisor_approval and approver.people:
            kind = (
                "request.urgent_pending" if data.priority == Priority.URGENT else "request.pending_approval"
            )
            notify_many(approver.people, kind, ref=req)
        else:
            _route_without_approval(req, person, approver)
        return req


def _route_without_approval(req: Request, person: Person, approver: routing.Approver) -> None:
    """Types like "incident" skip approval: go straight to the responding unit (section 7.1)."""
    _set_request_status(req, RS.APPROVED, person, skipped_approval=True, approved_at=timezone.now())
    targets: list[tuple[Person, str]] = []
    if req.type.responder_unit_id:
        head = _unit_responsible(req.type.responder_unit_id)
        targets = [(p, RoleLabel.RESPONSIBLE) for p in head]
    if not targets:
        targets = [(p, RoleLabel.RESPONSIBLE) for p in approver.people]
    if not targets:
        raise FlowError("هیچ‌کس برای دریافت این درخواست پیدا نشد. با ادمین تماس بگیرید.")
    _create_tasks(
        req, actor=person, picks=targets, supervisor=routing.first_person(approver) or targets[0][0]
    )
    if req.priority == Priority.URGENT:
        notify_many([p for p in approver.people if p.pk != person.pk], "request.incident", ref=req)


def _unit_responsible(unit_id: int) -> list[Person]:
    """Holders (or delegates) of the top post of a unit."""
    from org.models import Position

    posts = list(Position.objects.filter(unit_id=unit_id, status="active").select_related("parent_position"))
    ids = {p.pk for p in posts}
    tops = [p for p in posts if p.parent_position_id not in ids]
    for post in sorted(tops, key=lambda p: (p.sort_order, p.pk)):
        people = routing.people_for_position(post)
        if people:
            return people
    return []


# --- approve / reject / refer (section 7.1) -------------------------------------------------------


def can_decide(person: Person, req: Request) -> bool:
    return can(person, "request.approve") and routing.acts_for(person, approver_of(req))


def can_refer(person: Person, req: Request) -> bool:
    if not can(person, "request.refer"):
        return False
    if req.approver_id == person.pk or routing.acts_for(person, approver_of(req)):
        return True
    return Task.objects.filter(request=req, supervisor=person).exists()


def approve(person: Person, req: Request) -> Request:
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if not can_decide(person, req):
            raise FlowError("فقط سرپرست درخواست‌دهنده یا جانشین او می‌تواند تأیید کند.")
        if req.status == RS.APPROVED:
            return req  # double press
        _set_request_status(req, RS.APPROVED, person, approver=person, approved_at=timezone.now())
        notify(req.requester, "request.approved", ref=req)
        return req


def reject(person: Person, req: Request, reason: str) -> Request:
    reason = (reason or "").strip()
    if not reason:
        raise FlowError("برای رد درخواست، دلیل لازم است.")
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if not can_decide(person, req):
            raise FlowError("فقط سرپرست درخواست‌دهنده یا جانشین او می‌تواند رد کند.")
        _set_request_status(
            req, RS.REJECTED, person, approver=person, reject_reason=reason[:1000], approved_at=None
        )
        notify(req.requester, "request.rejected", ref=req)
        return req


def resubmit(person: Person, req: Request, *, description: str, place: str) -> Request:
    """After a rejection the requester may correct the request and send it again."""
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if req.requester_id != person.pk:
            raise FlowError("فقط درخواست‌دهنده می‌تواند درخواست را دوباره بفرستد.")
        _set_request_status(
            req, RS.SUBMITTED, person, description=description.strip()[:2000], place_text=place.strip()[:200]
        )
        notify_many(approver_of(req).people, "request.pending_approval", ref=req)
        return req


def cancel(person: Person, req: Request) -> Request:
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if req.requester_id != person.pk:
            raise FlowError("فقط درخواست‌دهنده می‌تواند درخواست را لغو کند.")
        _set_request_status(req, RS.CANCELLED, person, closed_at=timezone.now())
        return req


@dataclass(frozen=True)
class Suggestion:
    person: Person
    post_title: str
    role_label: str


def suggestions(req: Request) -> list[Suggestion]:
    """People of the type's responding unit with a default role label (section 7.1)."""
    if not req.type.responder_unit_id:
        return []
    result = []
    for person, post in routing.unit_members(req.type.responder_unit_id):
        label = RoleLabel.RESPONSIBLE if post.level in ("manager", "head", "supervisor") else RoleLabel.WORKER
        result.append(Suggestion(person, post.title, label))
    return result


def refer(person: Person, req: Request, picks: list[tuple[Person, str]]) -> list[Task]:
    """After approval, the supervisor refers the request to one or more people (or all)."""
    if not picks:
        raise FlowError("حداقل یک نفر را برای ارجاع انتخاب کنید.")
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if not can_refer(person, req):
            raise FlowError("شما اجازه ارجاع این درخواست را ندارید.")
        if req.status == RS.SUBMITTED:
            raise FlowError("بدون تأیید، ارجاع ممکن نیست.")
        if req.status in (RS.REJECTED, RS.CLOSED, RS.CANCELLED):
            raise FlowError("این درخواست قابل ارجاع نیست.")
        return _create_tasks(req, actor=person, picks=picks, supervisor=person)


def _create_tasks(
    req: Request, *, actor: Person, picks: list[tuple[Person, str]], supervisor: Person
) -> list[Task]:
    tasks = []
    seen: set[int] = set()
    already = set(
        Task.objects.filter(request=req, status__in=OPEN_TASK_STATUSES).values_list(
            "assigned_to_id", flat=True
        )
    )
    for target, label in picks:
        if target.pk in seen or target.pk in already:
            continue
        seen.add(target.pk)
        if label not in RoleLabel.values:
            label = RoleLabel.WORKER
        task = Task.objects.create(
            request=req,
            title=req.type.name + (f" — {req.place_text}" if req.place_text else ""),
            description=req.description,
            role_label=label,
            assigned_to=target,
            assigned_by=actor,
            supervisor=supervisor,
            due_at=req.due_at,
        )
        log_event(
            "task.assigned",
            actor=actor,
            obj=task,
            after={"request": req.pk, "assigned_to": target.pk, "role": label},
        )
        urgent = req.priority == Priority.URGENT
        notify(target, "task.urgent_assigned" if urgent else "task.assigned", ref=task)
        tasks.append(task)
    if not tasks:
        raise FlowError("این افراد از قبل همین کار را دارند.")
    if req.status in (RS.APPROVED, RS.RETURNED, RS.DONE):
        _set_request_status(req, RS.ASSIGNED, actor)
    notify(req.requester, "request.assigned", ref=req)
    return tasks


def _sync_request(req: Request | None, actor: Person | None) -> None:
    """Derive the request status from its tasks after a task changed."""
    if req is None or req.status in (RS.SUBMITTED, RS.REJECTED, RS.APPROVED, RS.CLOSED, RS.CANCELLED):
        return
    statuses = list(
        Task.objects.filter(request=req).exclude(status=TS.CLOSED).values_list("status", flat=True)
    )
    if not statuses:
        return
    open_ = [s for s in statuses if s in (TS.ASSIGNED, TS.SEEN, TS.IN_PROGRESS)]
    if not open_ and TS.DONE in statuses:
        new = RS.DONE
    elif TS.IN_PROGRESS in statuses:
        new = RS.IN_PROGRESS
    elif TS.SEEN in statuses:
        new = RS.SEEN
    elif TS.ASSIGNED in statuses:
        new = RS.ASSIGNED
    else:
        new = RS.RETURNED
    if new == req.status:
        return
    previous = req.status
    _set_request_status(req, new, actor)
    if new == RS.DONE:
        notify(req.requester, "request.done", ref=req)
    elif new in (RS.SEEN, RS.IN_PROGRESS) and previous == RS.ASSIGNED:
        notify(req.requester, "request.seen", ref=req)
    elif new == RS.RETURNED:
        notify(req.requester, "request.returned", ref=req)


# --- requester: confirm / send back (section 7.1) ---------------------------------------------------


def confirm(person: Person, req: Request) -> Request:
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if req.requester_id != person.pk:
            raise FlowError("فقط درخواست‌دهنده می‌تواند درخواست را ببندد.")
        if req.status == RS.CLOSED:
            return req
        now = timezone.now()
        _set_request_status(req, RS.CLOSED, person, closed_at=now)
        for task in Task.objects.select_for_update().filter(request=req, status=TS.DONE):
            _set_task_status(task, TS.CLOSED, person, closed_at=now)
            notify(task.assigned_to, "request.closed", ref=req)
        return req


def reopen(person: Person, req: Request, note: str = "") -> Request:
    """«برگردان»: the problem is not solved; the same people get the work back."""
    with system_context(), transaction.atomic():
        req = _lock_request(req.pk)
        if req.requester_id != person.pk:
            raise FlowError("فقط درخواست‌دهنده می‌تواند کار را برگرداند.")
        if req.status != RS.DONE:
            raise FlowError("فقط درخواست انجام‌شده را می‌توان برگرداند.")
        for task in Task.objects.select_for_update().filter(request=req, status=TS.DONE):
            _set_task_status(task, TS.ASSIGNED, person, done_at=None, seen_at=None, started_at=None)
            notify(task.assigned_to, "request.reopened", ref=task)
        log_event("request.reopened", actor=person, obj=req, after={"note_given": bool(note.strip())})
        _sync_request(req, person)
        return req


# --- task actions (sections 7.2, 7.3) ------------------------------------------------------------


def _own_task(person: Person, task: Task) -> None:
    if task.assigned_to_id != person.pk:
        raise FlowError("این کار به شما ارجاع نشده است.")


def mark_seen(person: Person, task: Task) -> Task:
    """«مشاهده کردم»: records the time and the person, and the work starts."""
    with system_context(), transaction.atomic():
        task = _lock_task(task.pk)
        _own_task(person, task)
        if task.status in (TS.SEEN, TS.IN_PROGRESS, TS.DONE):
            return task  # double press
        now = timezone.now()
        _set_task_status(task, TS.SEEN, person, seen_at=now)
        _set_task_status(task, TS.IN_PROGRESS, person, started_at=now)
        notify(task.assigned_by, "task.seen", ref=task)
        if task.request_id:
            _sync_request(task.request, person)
        return task


def mark_done(person: Person, task: Task, note: str = "", files: list[StoredFile] | None = None) -> Task:
    """«انجام و تکمیل شد»: optional note and photo."""
    with system_context(), transaction.atomic():
        task = _lock_task(task.pk)
        _own_task(person, task)
        if task.status in (TS.DONE, TS.CLOSED):
            return task  # double press
        now = timezone.now()
        if task.status == TS.ASSIGNED:
            _set_task_status(task, TS.SEEN, person, seen_at=now)
        _set_task_status(task, TS.DONE, person, done_at=now, done_note=note.strip()[:2000])
        _attach(task, files or [], person)
        notify(task.assigned_by, "task.done", ref=task)
        if task.request_id:
            _sync_request(task.request, person)
        return task


def reassign_suggestions(task: Task) -> list[Suggestion]:
    """Same-unit or same-post colleagues of the current receiver (section 7.3)."""
    row = routing.primary_row(task.assigned_to)
    if row is None:
        return []
    taken = set(Task.objects.filter(pk=task.pk).values_list("assigned_to_id", flat=True))
    result = []
    for person, post in routing.unit_members(row.position.unit_id):
        if person.pk in taken:
            continue
        label = RoleLabel.RESPONSIBLE if post.level in ("manager", "head", "supervisor") else task.role_label
        result.append(Suggestion(person, post.title, label))
    return result


def _supervisor_for(task: Task) -> Person:
    if task.supervisor is not None:
        return task.supervisor
    sup = routing.first_person(routing.supervisor_of(task.assigned_to))
    return sup or task.assigned_by


def decline(
    person: Person,
    task: Task,
    *,
    reason: str,
    note: str = "",
    to_person: Person | None = None,
) -> Task:
    """«نمی‌توانم»: re-assign to a suggested person, or return to the supervisor.

    After `reassign.max` re-assignments the task goes back to the supervisor automatically.
    """
    if reason not in DeclineReason.values:
        raise FlowError("دلیل را انتخاب کنید.")
    if reason == DeclineReason.OTHER and not note.strip():
        raise FlowError("برای «دلیل دیگر» توضیح بنویسید.")
    with system_context(), transaction.atomic():
        task = _lock_task(task.pk)
        last = task.transfers.order_by("-at", "-pk").first()
        if last is not None and last.from_person_id == person.pk and task.assigned_to_id != person.pk:
            return task  # double press: this person already handed the task on
        _own_task(person, task)
        if task.status == TS.DECLINED:
            return task
        now = timezone.now()
        _set_task_status(
            task,
            TS.DECLINED,
            person,
            declined_at=now,
            decline_reason=reason,
            decline_note=note.strip()[:1000],
        )
        supervisor = _supervisor_for(task)
        cap_reached = task.reassign_count >= get_int("reassign.max")
        if to_person is not None and to_person.pk == person.pk:
            raise FlowError("نمی‌توانید کار را به خودتان واگذار کنید.")
        if to_person is not None and not cap_reached:
            if (
                task.request_id is not None
                and Task.objects.filter(
                    request_id=task.request_id, assigned_to=to_person, status__in=OPEN_TASK_STATUSES
                )
                .exclude(pk=task.pk)
                .exists()
            ):
                raise FlowError("این فرد از قبل همین کار را دارد.")
            TaskTransfer.objects.create(
                task=task, from_person=person, to_person=to_person, reason=reason, note=note.strip()[:1000]
            )
            _set_task_status(
                task,
                TS.ASSIGNED,
                person,
                assigned_to=to_person,
                reassign_count=task.reassign_count + 1,
                assigned_at=now,
                seen_at=None,
                started_at=None,
            )
            notify(to_person, "task.assigned", ref=task)
            notify(supervisor, "task.reassigned", ref=task)
        else:
            TaskTransfer.objects.create(
                task=task,
                from_person=person,
                to_person=supervisor,
                reason=reason,
                note=note.strip()[:1000],
                by_supervisor_return=True,
            )
            task.assigned_to = supervisor
            task.save(update_fields=["assigned_to", "updated_at"])
            log_event(
                "task.returned_to_supervisor",
                actor=person,
                obj=task,
                after={"supervisor": supervisor.pk, "cap_reached": cap_reached},
            )
            notify(supervisor, "task.returned", ref=task)
        if task.request_id:
            _sync_request(task.request, person)
        return task


def can_supervise(person: Person, task: Task) -> bool:
    if task.supervisor_id == person.pk:
        return True
    return bool(task.request is not None and can_refer(person, task.request))


def supervisor_reassign(person: Person, task: Task, to_person: Person, label: str | None = None) -> Task:
    """The supervisor re-refers a returned task, or changes a direct re-assignment within the window."""
    with system_context(), transaction.atomic():
        task = _lock_task(task.pk)
        if not can_supervise(person, task):
            raise FlowError("فقط سرپرست این کار می‌تواند آن را دوباره ارجاع دهد.")
        now = timezone.now()
        if task.status == TS.DECLINED:
            pass
        elif task.status == TS.ASSIGNED and task.reassign_count:
            last = task.transfers.order_by("-at").first()
            window = timedelta(minutes=get_int("reassign.supervisor_change_minutes"))
            if last is None or now - last.at > window:
                raise FlowError("مهلت تغییر این واگذاری گذشته است.")
            _set_task_status(task, TS.DECLINED, person, declined_at=now)
        else:
            raise FlowError("این کار منتظر ارجاع دوباره نیست.")
        previous = task.assigned_to
        TaskTransfer.objects.create(task=task, from_person=previous, to_person=to_person, note="ارجاع سرپرست")
        _set_task_status(
            task,
            TS.ASSIGNED,
            person,
            assigned_to=to_person,
            assigned_by=person,
            assigned_at=now,
            seen_at=None,
            started_at=None,
            role_label=label if label in RoleLabel.values else task.role_label,
        )
        notify(to_person, "task.assigned", ref=task)
        if task.request_id:
            _sync_request(task.request, person)
        return task


# --- queries for pages ----------------------------------------------------------------------------


def pending_approvals(person: Person) -> list[Request]:
    """Requests waiting for this person's decision (holder or delegate of the approval post)."""
    if not can(person, "request.approve"):
        return []
    from org.access import acting_positions

    position_ids = [p.pk for p in acting_positions(person)]
    from django.db.models import Q

    qs = Request.objects.filter(status=RS.SUBMITTED).filter(
        Q(approval_position_id__in=position_ids) | Q(approval_person=person)
    )
    rows = list(qs.select_related("type", "requester").order_by("created_at"))
    return sorted(rows, key=lambda r: PRIORITY_ORDER.get(r.priority, 9))


def returned_tasks(person: Person) -> list[Task]:
    """Tasks given back to this supervisor for a new referral."""
    return list(
        Task.objects.filter(assigned_to=person, status=TS.DECLINED).select_related("request", "request__type")
    )


def handover_transfer(task: Task, to_person: Person, actor: Person) -> Task:
    """Shift handover: an open task moves to the next shift with its whole history (section 12.1)."""
    with system_context(), transaction.atomic():
        task = _lock_task(task.pk)
        if task.status not in (TS.ASSIGNED, TS.SEEN, TS.IN_PROGRESS) or task.assigned_to_id == to_person.pk:
            return task
        previous = task.assigned_to
        TaskTransfer.objects.create(task=task, from_person=previous, to_person=to_person, note="تحویل شیفت")
        task.assigned_to = to_person
        task.save(update_fields=["assigned_to", "updated_at"])
        log_event(
            "task.handed_over",
            actor=actor,
            obj=task,
            before={"assigned_to": previous.pk},
            after={"assigned_to": to_person.pk},
        )
        notify(to_person, "task.assigned", ref=task)
        return task
