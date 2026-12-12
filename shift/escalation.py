"""One generic follow-up engine for tasks, approvals and shift handovers (sections 7.4, 11.4, 12.3).

Every minute `run()` walks the active `escalation_rules`. A rule watches one *kind* of item; a
*source* lists the open items of that kind with their reference time (assigned at, due at, shift
end, read deadline...). When `now >= reference + offset` the rule fires once per target person
(and once more every `repeat_minutes` if set). `escalation_log` has a unique key, so running the
job again never sends the same alert twice.

Rules with `records_delay` write one `delay_records` row in the name of the item's *subject* (the
receiver of a task, the approver, the person handing over...), and the person is always notified:
no delay is recorded without the person knowing. For a task that was returned with «نمی‌توانم»,
the subject is the supervisor holding it, so the delay is in the supervisor's name.

The clock is injectable: `run(now=...)` — tests use a fake time.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.activity import log_event, snapshot
from core.config import get_dict
from core.notifications import notify
from core.rls import system_context
from identity.models import Person
from shift.models import (
    DelayKind,
    DelayRecord,
    DelayStatus,
    EscalationLog,
    EscalationRule,
    EscalationTarget,
    Handover,
    HandoverReceipt,
)

# --- items ---------------------------------------------------------------------------------------


@dataclass
class Item:
    """An open thing that someone has to act on."""

    ref_type: str
    ref_id: int
    obj: Any
    at: datetime  # reference time of the ladder
    subject: Person | None  # whose job it is (target "self", delay owner)
    supervisor: Person | None = None  # target "supervisor"
    priority: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Source:
    ref_type: str
    delay_kind: str
    items: Callable[[datetime], Iterable[Item]]
    open_ids: Callable[[], set[int]]
    # notification kinds per target
    remind: str = "followup.reminder"
    alert: str = "followup.supervisor"
    escalate: str = "followup.escalated"
    # for items that are per person (one duty, many people): is this delay row still open?
    still_open: Callable[[DelayRecord], bool] | None = None


def _task_items(statuses: tuple[str, ...], ref: str) -> Callable[[datetime], Iterable[Item]]:
    def items(now: datetime) -> Iterable[Item]:
        from work.flow import _supervisor_for
        from work.models import Task

        qs = Task.objects.filter(status__in=statuses).select_related(
            "request", "assigned_to", "assigned_by", "supervisor"
        )
        if ref == "due_at":
            qs = qs.filter(due_at__isnull=False, due_at__lte=now)
        for task in qs:
            at = task.due_at if ref == "due_at" else task.assigned_at
            if at is None:
                continue
            yield Item(
                "work.task",
                task.pk,
                task,
                at,
                task.assigned_to,
                _supervisor_for(task),
                task.request.priority if task.request_id and task.request else "normal",
            )

    return items


def _task_open_ids(statuses: tuple[str, ...]) -> Callable[[], set[int]]:
    def ids() -> set[int]:
        from work.models import Task

        return set(Task.objects.filter(status__in=statuses).values_list("pk", flat=True))

    return ids


def _approval_items(now: datetime) -> Iterable[Item]:
    from work import routing
    from work.flow import approver_of
    from work.models import Request, RequestStatus

    for req in Request.objects.filter(status=RequestStatus.SUBMITTED).select_related(
        "approval_position", "approval_person"
    ):
        approver = routing.first_person(approver_of(req))
        yield Item("work.request", req.pk, req, req.created_at, approver, approver, req.priority)


def _approval_open_ids() -> set[int]:
    from work.models import Request, RequestStatus

    return set(Request.objects.filter(status=RequestStatus.SUBMITTED).values_list("pk", flat=True))


_UNSUBMITTED = ("open", "late")


def _handover_items(now: datetime) -> Iterable[Item]:
    from shift.handover import shift_supervisor_of

    for h in Handover.objects.filter(status__in=_UNSUBMITTED).select_related("from_person"):
        sup = shift_supervisor_of(h.from_person)
        yield Item("shift.handover", h.pk, h, h.due_at, h.from_person, sup)


def _handover_open_ids() -> set[int]:
    return set(Handover.objects.filter(status__in=_UNSUBMITTED).values_list("pk", flat=True))


def _receipt_items(now: datetime) -> Iterable[Item]:
    from shift.handover import shift_supervisor_of

    for r in HandoverReceipt.objects.filter(read_at__isnull=True).select_related("to_person", "handover"):
        sup = shift_supervisor_of(r.to_person)
        yield Item("shift.handoverreceipt", r.pk, r, r.due_at, r.to_person, sup)


def _receipt_open_ids() -> set[int]:
    return set(HandoverReceipt.objects.filter(read_at__isnull=True).values_list("pk", flat=True))


def _duty_items(now: datetime) -> Iterable[Item]:
    from work import routing
    from work.duties import open_ack_pairs

    for duty, person in open_ack_pairs():
        sup = routing.first_person(routing.supervisor_of(person))
        yield Item("org.positionduty", duty.pk, duty, duty.updated_at, person, sup)


def _duty_open_ids() -> set[int]:
    from work.duties import open_ack_pairs

    return {duty.pk for duty, _ in open_ack_pairs()}


def _duty_still_open(record: DelayRecord) -> bool:
    from org.models import DutyAck, PositionDuty

    duty = PositionDuty.objects.filter(pk=record.ref_id).first()
    if duty is None or not duty.is_active:
        return False
    return not DutyAck.objects.filter(duty=duty, person_id=record.person_id, version=duty.version).exists()


def _sources() -> dict[str, Source]:
    from work.models import OPEN_TASK_STATUSES, TaskStatus

    return {
        "task_unseen": Source(
            "work.task",
            DelayKind.TASK_LATE,
            _task_items((TaskStatus.ASSIGNED,), "assigned_at"),
            _task_open_ids((TaskStatus.ASSIGNED,)),
        ),
        "task_overdue": Source(
            "work.task",
            DelayKind.TASK_LATE,
            _task_items(OPEN_TASK_STATUSES, "due_at"),
            _task_open_ids(OPEN_TASK_STATUSES),
        ),
        "approval_pending": Source(
            "work.request", DelayKind.APPROVAL_LATE, _approval_items, _approval_open_ids
        ),
        "handover_submit": Source(
            "shift.handover",
            DelayKind.HANDOVER_LATE,
            _handover_items,
            _handover_open_ids,
            remind="handover.reminder",
            alert="handover.missing",
            escalate="handover.missing",
        ),
        "handover_read": Source(
            "shift.handoverreceipt",
            DelayKind.READ_LATE,
            _receipt_items,
            _receipt_open_ids,
            remind="handover.read_required",
            alert="handover.unread",
            escalate="handover.unread",
        ),
        "duty_ack": Source(
            "org.positionduty",
            DelayKind.ACK_LATE,
            _duty_items,
            _duty_open_ids,
            remind="duty.changed",
            alert="duty.unacknowledged",
            escalate="duty.unacknowledged",
            still_open=_duty_still_open,
        ),
    }


KINDS = ("task_unseen", "task_overdue", "approval_pending", "handover_submit", "handover_read", "duty_ack")

# Other apps add their own watched kinds (forms: "form_step_pending", letters: "letter_deadline").
EXTRA_SOURCES: dict[str, Callable[[], Source]] = {}


def register_source(kind: str, factory: Callable[[], Source]) -> None:
    EXTRA_SOURCES[kind] = factory


def all_kinds() -> list[str]:
    return [*KINDS, *EXTRA_SOURCES]


# --- rules ---------------------------------------------------------------------------------------


def offset_of(rule: EscalationRule) -> timedelta:
    """Minutes relative to the reference time. With a setting key, the settings table gives the size."""
    if rule.setting_key and rule.setting_field:
        minutes = int(get_dict(rule.setting_key).get(rule.setting_field, 0) or 0)
        sign = -1 if rule.offset_minutes < 0 else 1
        return timedelta(minutes=sign * minutes)
    return timedelta(minutes=rule.offset_minutes)


def _matches_priority(rule: EscalationRule, item: Item) -> bool:
    if not rule.priority.strip():
        return True
    wanted = {p.strip() for p in rule.priority.split(",") if p.strip()}
    return (item.priority or "normal") in wanted


def targets_for(rule: EscalationRule, item: Item) -> list[Person]:
    from work import routing

    person: Person | None
    if rule.target == EscalationTarget.SELF:
        person = item.subject
    elif rule.target == EscalationTarget.SUPERVISOR:
        person = item.supervisor
    elif rule.target == EscalationTarget.NEXT_SUPERIOR:
        base = item.supervisor or item.subject
        person = routing.first_person(routing.supervisor_of(base)) if base else None
        if person is not None and base is not None and person.pk == base.pk:
            person = None
    else:  # head
        person = routing.unit_head(item.subject) if item.subject else None
    return [person] if person is not None else []


# --- the engine ----------------------------------------------------------------------------------


@dataclass
class RunReport:
    alerts: int = 0
    delays: int = 0
    marked_delayed: int = 0
    resolved: int = 0


def _notification_kind(source: Source, rule: EscalationRule) -> str:
    if rule.target == EscalationTarget.SELF:
        return source.remind
    if rule.target == EscalationTarget.SUPERVISOR:
        return source.alert
    return source.escalate


def _log_once(rule: EscalationRule, item: Item, target: Person, seq: int, now: datetime) -> bool:
    """True when this alert had not been sent yet (and is now logged)."""
    try:
        with transaction.atomic():
            _, created = EscalationLog.objects.get_or_create(
                rule=rule,
                ref_type=item.ref_type,
                ref_id=item.ref_id,
                target_person=target,
                seq=seq,
                defaults={"fired_at": now},
            )
    except IntegrityError:
        return False
    return created


def _acknowledged(rule: EscalationRule, item: Item, target: Person) -> bool:
    return EscalationLog.objects.filter(
        rule=rule,
        ref_type=item.ref_type,
        ref_id=item.ref_id,
        target_person=target,
        acknowledged_at__isnull=False,
    ).exists()


def record_delay(
    person: Person, kind: str, ref_type: str, ref_id: int, due_at: datetime, now: datetime
) -> DelayRecord | None:
    """One delay row per person and item; the person is notified in the same transaction."""
    record, created = DelayRecord.objects.get_or_create(
        person=person,
        kind=kind,
        ref_type=ref_type,
        ref_id=ref_id,
        defaults={"due_at": due_at, "notified_person_at": now},
    )
    if not created:
        return None
    log_event(
        "delay.recorded", obj=record, after=snapshot(record, ["person_id", "kind", "ref_type", "ref_id"])
    )
    notify(person, "delay.recorded", ref=record)
    return record


def _mark_task_delayed(task: Any, now: datetime) -> bool:
    from work.models import Task

    updated = Task.objects.filter(pk=task.pk, is_delayed=False).update(is_delayed=True, delayed_at=now)
    if updated:
        log_event("task.delayed", obj=task, after={"is_delayed": True})
    return bool(updated)


def _fire(rule: EscalationRule, source: Source, item: Item, now: datetime, report: RunReport) -> None:
    fire_at = item.at + offset_of(rule)
    if now < fire_at or not _matches_priority(rule, item):
        return
    seq = 0
    if rule.repeat_minutes:
        seq = int((now - fire_at) / timedelta(minutes=rule.repeat_minutes))
    for target in targets_for(rule, item):
        if seq and _acknowledged(rule, item, target):
            continue  # «پیگیری شد»: no more repeats
        if _log_once(rule, item, target, seq, now):
            notify(target, _notification_kind(source, rule), ref=item.obj)
            report.alerts += 1
    if (
        rule.records_delay
        and item.subject is not None
        and record_delay(item.subject, source.delay_kind, item.ref_type, item.ref_id, item.at, now)
    ):
        report.delays += 1
    if rule.marks_delayed and item.ref_type == "work.task" and _mark_task_delayed(item.obj, now):
        report.marked_delayed += 1


def _resolve_finished(source: Source, now: datetime) -> int:
    """Close the open delay rows whose item is no longer open (the work was finally done)."""
    still_open = source.open_ids()
    done = 0
    for record in DelayRecord.objects.filter(
        kind=source.delay_kind,
        ref_type=source.ref_type,
        status__in=(DelayStatus.OPEN, DelayStatus.EXCUSED),
        actual_at__isnull=True,
    ):
        if record.ref_id in still_open and (source.still_open is None or source.still_open(record)):
            continue
        record.actual_at = now
        record.save(update_fields=["actual_at", "updated_at"])
        log_event("delay.closed", obj=record, after={"actual_at": now})
        done += 1
    return done


def run(now: datetime | None = None) -> RunReport:
    """One pass of the engine. Safe to run as often as wanted."""
    now = now or timezone.now()
    report = RunReport()
    sources = _sources()
    sources.update({kind: factory() for kind, factory in EXTRA_SOURCES.items()})
    rules = list(EscalationRule.objects.filter(active=True).order_by("kind", "sort_order", "pk"))
    with system_context():
        for kind in all_kinds():
            source = sources[kind]
            kind_rules = [r for r in rules if r.kind == kind]
            if kind_rules:
                for item in list(source.items(now)):
                    with transaction.atomic():
                        for rule in kind_rules:
                            _fire(rule, source, item, now, report)
        for ref in {(s.delay_kind, s.ref_type): s for s in sources.values()}.values():
            with transaction.atomic():
                report.resolved += _resolve_finished(ref, now)
    return report


# --- supervisor actions (section 12.3) -----------------------------------------------------------


class EscalationError(ValueError):
    pass


def can_excuse(person: Person, record: DelayRecord) -> bool:
    from work import routing

    if record.person_id == person.pk:
        return False
    if routing.acts_for(person, routing.supervisor_of(record.person)):
        return True
    above = routing.next_superior(record.person)
    return above is not None and above.pk == person.pk


def excuse(person: Person, record: DelayRecord, reason: str) -> DelayRecord:
    """The supervisor marks a delay «با دلیل» (for example sickness). The change is logged."""
    reason = reason.strip()
    if not reason:
        raise EscalationError("دلیل را بنویسید.")
    if not can_excuse(person, record):
        raise EscalationError("فقط سرپرست این فرد می‌تواند تأخیر را «با دلیل» ثبت کند.")
    with system_context(), transaction.atomic():
        record = DelayRecord.objects.select_for_update().get(pk=record.pk)
        if record.status == DelayStatus.EXCUSED:
            return record
        before = snapshot(record, ["status"])
        record.status = DelayStatus.EXCUSED
        record.excused_by = person
        record.reason = reason[:1000]
        record.save(update_fields=["status", "excused_by", "reason", "updated_at"])
        log_event("delay.excused", actor=person, obj=record, before=before, after={"status": record.status})
        notify(record.person, "delay.excused", ref=record)
        return record


def acknowledge(person: Person, ref_type: str, ref_id: int) -> int:
    """«پیگیری شد»: the person stops further repeats of the alerts sent to him/her for this item."""
    with system_context(), transaction.atomic():
        rows = EscalationLog.objects.filter(
            ref_type=ref_type, ref_id=ref_id, target_person=person, acknowledged_at__isnull=True
        )
        count = rows.update(acknowledged_at=timezone.now())
        if count:
            log_event("followup.acknowledged", actor=person, object_type=ref_type, object_id=ref_id)
        return count
