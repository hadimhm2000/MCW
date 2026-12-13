"""Offline actions of daily work: submit a request, «مشاهده کردم», «انجام و تکمیل شد», «نمی‌توانم»,
and «پایان شیفت». Conflict rule: if the task is no longer this person's (re-assigned or returned while
the device was offline) nothing is changed and the person is told."""

from __future__ import annotations

import uuid
from typing import Any

from core.offline import Conflict, OpResult, Rejected, register
from identity.models import Person
from org.access import can
from work import flow
from work.models import RequestType, Task, TaskStatus

REASSIGNED = "این کار در این فاصله به نفر دیگری سپرده شد؛ اقدام شما ثبت نشد."


def _need(person: Person, perm: str) -> None:
    if not can(person, perm):
        raise Rejected("اجازه این کار را ندارید.")


def _task(person: Person, payload: dict[str, Any]) -> Task:
    from work.request_views import visible

    raw = str(payload.get("task_id", ""))
    task = Task.objects.filter(pk=int(raw)).select_related("request").first() if raw.isdigit() else None
    if task is None or not visible(person, "kh_can_see_task", task.pk):
        raise Rejected("کار پیدا نشد.")
    return task


def _mine(person: Person, task: Task) -> None:
    if task.assigned_to_id != person.pk:
        raise Conflict(REASSIGNED)


def request_submit(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> OpResult:
    _need(person, "request.create")
    rtype = RequestType.objects.filter(code=str(payload.get("type", "")), status="active").first()
    if rtype is None:
        raise Rejected("نوع درخواست پیدا نشد.")
    try:
        req = flow.submit(
            person,
            flow.NewRequest(
                rtype=rtype,
                place=str(payload.get("place", ""))[:200],
                description=str(payload.get("description", ""))[:500],
                priority=str(payload.get("priority") or rtype.default_priority),
                client_uuid=client_uuid,
            ),
        )
    except flow.FlowError as exc:
        raise Rejected(str(exc)) from None
    return OpResult("applied", "درخواست ثبت شد.", {"url": f"/requests/{req.pk}/"})


def task_seen(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> OpResult:
    _need(person, "task.own")
    task = _task(person, payload)
    if task.status in (TaskStatus.DONE, TaskStatus.CLOSED) and task.assigned_to_id == person.pk:
        return OpResult("applied", "کار قبلاً انجام شده بود.")  # "done" arrived first
    _mine(person, task)
    flow.mark_seen(person, task)
    return OpResult("applied", "ثبت شد: مشاهده کردم.")


def task_done(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> OpResult:
    _need(person, "task.own")
    task = _task(person, payload)
    _mine(person, task)
    if task.status == TaskStatus.DECLINED:
        raise Conflict(REASSIGNED)
    flow.mark_done(person, task, note=str(payload.get("note", "")))
    return OpResult("applied", "ثبت شد: انجام و تکمیل شد.")


def task_cant(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> OpResult:
    _need(person, "task.own")
    task = _task(person, payload)
    _mine(person, task)
    if task.status in (TaskStatus.DONE, TaskStatus.CLOSED):
        raise Conflict("این کار پیش‌تر انجام شده است.")
    to_person = None
    raw = str(payload.get("to", ""))
    if raw.isdigit():
        allowed = {s.person.pk for s in flow.reassign_suggestions(task)}
        if int(raw) not in allowed:
            raise Rejected("این فرد در فهرست پیشنهادی نیست.")
        to_person = Person.objects.get(pk=int(raw))
    try:
        flow.decline(
            person,
            task,
            reason=str(payload.get("reason", "")),
            note=str(payload.get("note", "")),
            to_person=to_person,
        )
    except flow.FlowError as exc:
        raise Rejected(str(exc)) from None
    return OpResult("applied", "ثبت شد.")


def handover_submit(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> OpResult:
    from shift import handover
    from shift.models import Handover

    _need(person, "shift.handover")
    raw = str(payload.get("handover_id", ""))
    h = Handover.objects.filter(pk=int(raw), from_person=person).first() if raw.isdigit() else None
    if h is None:
        raise Rejected("تحویل پیدا نشد.")
    try:
        handover.submit(person, h, note=str(payload.get("note", "")), client_uuid=client_uuid)
    except handover.HandoverError as exc:
        raise Conflict(str(exc)) from None
    return OpResult("applied", "تحویل شیفت ثبت شد.")


def register_all() -> None:
    register("request_submit", request_submit)
    register("task_seen", task_seen)
    register("task_done", task_done)
    register("task_cant", task_cant)
    register("handover_submit", handover_submit)

    from work.todos import offline_add

    register("todo_add", offline_add)
