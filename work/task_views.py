"""Task cards and their three big actions (sections 7.2, 7.3): seen / can't do / done.

Every action is idempotent: a double press (or an offline resend) changes nothing the second time.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.files import FileRejectedError, store_upload
from core.models import FileKind
from core.permissions import require_login, require_permission
from identity.linked import attach_people
from work import flow
from work.models import Attachment, DeclineReason, Task, TaskStatus
from work.request_views import visible
from work.views import decorate, header_context


def _back(request: HttpRequest, task: Task) -> HttpResponse:
    target = request.POST.get("next") or request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = "/"
    return redirect(f"{target}#task-{task.pk}" if "#" not in target else target)


def get_task_for(person: Any, task_id: int) -> Task:
    task = Task.objects.select_related("request", "request__type").filter(pk=task_id).first()
    if task is None or not visible(person, "kh_can_see_task", task.pk):
        raise Http404
    attach_people([task], "assigned_to", "assigned_by", "supervisor")
    return task


@require_permission("task.own")
@require_POST
def task_seen(request: HttpRequest, task_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    task = get_task_for(person, task_id)
    try:
        flow.mark_seen(person, task)
    except flow.FlowError as exc:
        messages.error(request, str(exc))
    return _back(request, task)


@require_permission("task.own")
@require_POST
def task_done(request: HttpRequest, task_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    task = get_task_for(person, task_id)
    files = []
    upload = request.FILES.get("photo")
    try:
        if upload:
            files.append(
                store_upload(
                    owner=person,
                    data=upload.read(),
                    kind=FileKind.PHOTO,
                    purpose="task",
                    original_name=upload.name or "",
                )
            )
        flow.mark_done(person, task, note=request.POST.get("note", ""), files=files)
    except (flow.FlowError, FileRejectedError) as exc:
        messages.error(request, str(exc))
        return redirect("task_detail", task_id=task.pk)
    messages.success(request, "ثبت شد: انجام و تکمیل شد.")
    return _back(request, task)


@require_permission("task.own")
def task_cant(request: HttpRequest, task_id: int) -> HttpResponse:
    """«نمی‌توانم»: reason + re-assign to a suggested person, or return to the supervisor."""
    person = request.person  # type: ignore[attr-defined]
    task = get_task_for(person, task_id)
    if task.assigned_to_id != person.pk:
        raise Http404
    if request.method == "POST":
        target_id = request.POST.get("to", "")
        to_person = None
        if target_id.isdigit():
            allowed = {s.person.pk: s.person for s in flow.reassign_suggestions(task)}
            if int(target_id) not in allowed:
                messages.error(request, "این فرد در فهرست پیشنهادی نیست.")
                return redirect("task_cant", task_id=task.pk)
            to_person = allowed[int(target_id)]
        try:
            flow.decline(
                person,
                task,
                reason=request.POST.get("reason", ""),
                note=request.POST.get("note", ""),
                to_person=to_person,
            )
        except flow.FlowError as exc:
            messages.error(request, str(exc))
            return redirect("task_cant", task_id=task.pk)
        task.refresh_from_db()
        attach_people([task], "assigned_to")
        if task.status == TaskStatus.DECLINED:
            messages.success(request, "کار به سرپرست برگشت تا دوباره ارجاع دهد.")
        else:
            messages.success(request, f"کار به {task.assigned_to.full_name} واگذار شد.")
        return _back(request, task)
    return render(request, "work/task_cant.html", cant_context(task, person))


def cant_context(task: Task, person: Any) -> dict[str, Any]:
    from core.config import get_int

    return {
        "task": task,
        "reasons": DeclineReason.choices,
        "suggestions": flow.reassign_suggestions(task),
        "cap_reached": task.reassign_count >= get_int("reassign.max"),
        **header_context(person),
    }


@require_login
@require_GET
def task_detail(request: HttpRequest, task_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    task = get_task_for(person, task_id)
    decorate([task])
    return render(
        request,
        "work/task_detail.html",
        {
            "task": task,
            "mine": task.assigned_to_id == person.pk,
            "transfers": attach_people(task.transfers.all(), "from_person", "to_person"),
            "attachments": Attachment.objects.filter(owner_type="work.task", owner_id=task.pk),
            "request_attachments": Attachment.objects.filter(
                owner_type="work.request", owner_id=task.request_id
            )
            if task.request_id
            else [],
            **header_context(person),
        },
    )


@require_login
@require_GET
def my_tasks(request: HttpRequest) -> HttpResponse:
    from work.views import my_open_tasks

    person = request.person  # type: ignore[attr-defined]
    recent = attach_people(
        Task.objects.filter(assigned_to=person, status__in=(TaskStatus.DONE, TaskStatus.CLOSED))
        .select_related("request", "request__type")
        .order_by("-done_at")[:20],
        "assigned_by",
    )
    return render(
        request,
        "work/my_tasks.html",
        {
            "tasks": decorate(my_open_tasks(person)),
            "recent": recent,
            "nav": "tasks",
            "next": "/tasks/",
            **header_context(person),
        },
    )
