"""Request page, approval-and-referral screen, requester actions (step 2.3)."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.db import connection, transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.models import ActivityEvent
from core.permissions import require_login
from identity.models import Person
from work import flow
from work.models import Attachment, RequestStatus, RoleLabel, Task, TaskStatus
from work.models import Request as WorkRequest
from work.views import STATUS_BADGE, header_context

TIMELINE_LABELS = {
    "request.submitted": "ثبت شد",
    "request.approved": "تأیید سرپرست",
    "request.rejected": "رد شد",
    "request.assigned": "ارجاع شد",
    "request.seen": "دیده شد",
    "request.in_progress": "در حال انجام",
    "request.returned": "بازگردانده شد",
    "request.done": "انجام شد",
    "request.closed": "بسته شد",
    "request.cancelled": "لغو شد",
    "request.reopened": "درخواست‌دهنده برگرداند",
    "task.assigned": "ارجاع به یک نفر",
    "task.seen": "مشاهده کردم",
    "task.declined": "نمی‌توانم",
    "task.done": "انجام و تکمیل شد",
    "task.returned_to_supervisor": "برگشت به سرپرست",
}


def visible(person: Any, function: str, pk: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {function}(%s, %s)", [person.pk, pk])
        row = cursor.fetchone()
    return bool(row and row[0])


def get_request_for(person: Any, request_id: int) -> WorkRequest:
    req = (
        WorkRequest.objects.select_related("type", "requester", "approver", "type__responder_unit")
        .filter(pk=request_id)
        .first()
    )
    if req is None or not visible(person, "kh_can_see_request", req.pk):
        raise Http404
    return req


def timeline(req: WorkRequest) -> list[dict[str, Any]]:
    task_ids = [str(pk) for pk in req.tasks.values_list("pk", flat=True)]
    events = ActivityEvent.objects.filter(
        object_type="work.request", object_id=str(req.pk)
    ) | ActivityEvent.objects.filter(object_type="work.task", object_id__in=task_ids)
    rows = []
    for event in events.select_related("actor").order_by("at", "id"):
        label = TIMELINE_LABELS.get(event.action)
        if label:
            rows.append({"at": event.at, "label": label, "actor": event.actor})
    return rows


@require_login
@require_GET
def request_detail(request: HttpRequest, request_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    req = get_request_for(person, request_id)
    tasks = list(req.tasks.select_related("assigned_to", "assigned_by").order_by("id"))
    is_requester = req.requester_id == person.pk
    can_decide = req.status == RequestStatus.SUBMITTED and flow.can_decide(person, req)
    can_refer = req.status in (
        RequestStatus.APPROVED,
        RequestStatus.ASSIGNED,
        RequestStatus.SEEN,
        RequestStatus.IN_PROGRESS,
        RequestStatus.RETURNED,
    ) and flow.can_refer(person, req)
    returned = [t for t in tasks if t.status == TaskStatus.DECLINED and flow.can_supervise(person, t)]
    attachments = Attachment.objects.filter(owner_type="work.request", owner_id=req.pk)
    context = {
        "req": req,
        "tasks": tasks,
        "badge": STATUS_BADGE.get(RequestStatus(req.status)),
        "is_requester": is_requester,
        "can_decide": can_decide,
        "can_refer": can_refer,
        "suggestions": flow.suggestions(req) if (can_decide or can_refer or returned) else [],
        "returned": returned,
        "role_labels": RoleLabel.choices,
        "attachments": attachments,
        "timeline": timeline(req),
        **header_context(person),
    }
    return render(request, "work/request_detail.html", context)


def _picks(request: HttpRequest, req: WorkRequest) -> list[tuple[Person, str]]:
    suggested = {s.person.pk: s for s in flow.suggestions(req)}
    if request.POST.get("all"):
        ids = list(suggested)
    else:
        ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
    people = {p.pk: p for p in Person.objects.filter(pk__in=ids, status="active")}
    picks = []
    for pid in ids:
        if pid not in people:
            continue
        default = suggested[pid].role_label if pid in suggested else RoleLabel.WORKER
        picks.append((people[pid], request.POST.get(f"role_{pid}", default)))
    return picks


@require_login
@require_POST
def request_action(request: HttpRequest, request_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    req = get_request_for(person, request_id)
    action = request.POST.get("action", "")
    try:
        if action == "approve_refer":
            picks = _picks(request, req)
            with transaction.atomic():
                flow.approve(person, req)
                if picks:
                    flow.refer(person, req, picks)
            messages.success(request, "درخواست تأیید و ارجاع شد." if picks else "درخواست تأیید شد.")
        elif action == "refer":
            flow.refer(person, req, _picks(request, req))
            messages.success(request, "ارجاع انجام شد.")
        elif action == "reject":
            flow.reject(person, req, request.POST.get("reason", ""))
            messages.success(request, "درخواست رد شد و دلیل برای درخواست‌دهنده فرستاده شد.")
        elif action == "confirm":
            flow.confirm(person, req)
            messages.success(request, "درخواست بسته شد. ممنون.")
        elif action == "reopen":
            flow.reopen(person, req, request.POST.get("note", ""))
            messages.success(request, "کار برای انجام دوباره برگشت.")
        elif action == "cancel":
            flow.cancel(person, req)
            messages.success(request, "درخواست لغو شد.")
        elif action == "resubmit":
            flow.resubmit(
                person,
                req,
                description=request.POST.get("description", ""),
                place=request.POST.get("place", req.place_text),
            )
            messages.success(request, "درخواست دوباره برای سرپرست فرستاده شد.")
        elif action == "re_refer":
            task = Task.objects.get(pk=int(request.POST.get("task_id", "0")), request=req)
            target = Person.objects.get(pk=int(request.POST.get("person_id", "0")), status="active")
            flow.supervisor_reassign(person, task, target, request.POST.get("role"))
            messages.success(request, "کار دوباره ارجاع شد.")
        else:
            messages.error(request, "درخواست نامعتبر.")
    except flow.FlowError as exc:
        messages.error(request, str(exc))
    except (Task.DoesNotExist, Person.DoesNotExist, ValueError):
        messages.error(request, "انتخاب نامعتبر.")
    back_to = request.POST.get("next", "")
    if back_to and url_has_allowed_host_and_scheme(back_to, allowed_hosts={request.get_host()}):
        return redirect(back_to)
    return redirect("request_detail", request_id=req.pk)


@require_login
@require_GET
def approvals(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    return render(
        request,
        "work/approvals.html",
        {
            "pending": flow.pending_approvals(person),
            "returned": flow.returned_tasks(person),
            "status_badge": STATUS_BADGE,
            **header_context(person),
        },
    )


@require_login
@require_POST
def quick_approve(request: HttpRequest, request_id: int) -> HttpResponse:
    """One-tap approve (dashboard). The supervisor refers afterwards from the request page."""
    person = request.person  # type: ignore[attr-defined]
    req = get_request_for(person, request_id)
    try:
        flow.approve(person, req)
    except flow.FlowError as exc:
        messages.error(request, str(exc))
        return redirect("approvals")
    messages.success(request, "تأیید شد. حالا ارجاع دهید.")
    return redirect("request_detail", request_id=req.pk)
