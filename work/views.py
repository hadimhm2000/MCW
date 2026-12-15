"""Worker home page (section 6.1) and the 3-tap request submission.

Taps: 1) the big button (type) -> 2) place or device -> 3) a coloured priority button, which sends.
Photo / voice / short video and one sentence are optional on the last screen.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from core import menu
from core.files import FileRejectedError, store_upload
from core.models import FileKind
from core.notifications import unread_count, unread_work
from core.permissions import require_login, require_permission
from identity.linked import attach_people, post_titles
from org.access import can
from work import flow, routing
from work.models import (
    OPEN_TASK_STATUSES,
    PRIORITY_ORDER,
    Priority,
    Request,
    RequestStatus,
    RequestType,
    Task,
    TypeAction,
)
from work.request_types import buttons_for

MEDIA_FIELDS = (("photo", FileKind.PHOTO), ("voice", FileKind.VOICE), ("video", FileKind.VIDEO))
STATUS_BADGE = {
    RequestStatus.SUBMITTED: ("warn", "clock"),
    RequestStatus.REJECTED: ("urgent", "x"),
    RequestStatus.APPROVED: ("progress", "check"),
    RequestStatus.ASSIGNED: ("progress", "send"),
    RequestStatus.SEEN: ("progress", "eye"),
    RequestStatus.IN_PROGRESS: ("progress", "dot"),
    RequestStatus.RETURNED: ("warn", "undo"),
    RequestStatus.DONE: ("ok", "check"),
    RequestStatus.CLOSED: ("neutral", "check"),
    RequestStatus.CANCELLED: ("neutral", "x"),
}


def _unread_chat(person: Any) -> int:
    from chat.services import unread_total

    return unread_total(person) if can(person, "message.send") else 0


def header_context(person: Any) -> dict[str, Any]:
    from shift.models import HandoverReceipt

    row = routing.primary_row(person)
    return {
        "post_title": row.position.title if row else "",
        "shift_name": person.shift.name if person.shift_id else "",
        "unread": unread_count(person),
        "unread_work": unread_work(person),
        "unread_chat": _unread_chat(person),
        # «تحویل دریافتی» stays on the home page until «خوانده شد» (section 12.1)
        "handover_unread": HandoverReceipt.objects.filter(to_person=person, read_at__isnull=True).count(),
    }


def my_open_tasks(person: Any) -> list[Task]:
    tasks = list(
        Task.objects.filter(assigned_to=person, status__in=OPEN_TASK_STATUSES)
        .exclude(status="declined")
        .select_related("request", "request__type")
    )
    attach_people(tasks, "assigned_by")
    return sorted(
        tasks,
        key=lambda t: (
            PRIORITY_ORDER.get(t.request.priority if t.request else "normal", 9),
            t.due_at or t.created_at,
        ),
    )


def decorate(tasks: list[Task]) -> list[Task]:
    """Card helpers: `from_label` (the referrer's post title, else name) and `late`."""
    from django.utils import timezone

    now = timezone.now()
    labels = post_titles([task.assigned_by for task in attach_people(tasks, "assigned_by")])
    for task in tasks:
        task.from_label = labels[task.assigned_by_id]  # type: ignore[attr-defined]
        task.late = task.is_delayed or bool(task.due_at and task.due_at < now)  # type: ignore[attr-defined]
    return tasks


# the whole process ended: these leave «وضعیت درخواست‌های من» and go to «بایگانی»
ARCHIVED_REQUEST = (RequestStatus.CLOSED, RequestStatus.CANCELLED, RequestStatus.REJECTED)


def my_requests(person: Any, limit: int = 5) -> list[Request]:
    rows = (
        Request.objects.filter(requester=person)
        .exclude(status__in=ARCHIVED_REQUEST)
        .select_related("type")
        .order_by("-created_at")[:limit]
    )
    return list(rows)


@require_login
@require_GET
def home(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    position = routing.primary_position(person)
    context = {
        "nav": "home",
        **header_context(person),
        "buttons": buttons_for(position) if can(person, "request.create") else [],
        "task_count": len(my_open_tasks(person)),
        "pending_count": len(flow.pending_approvals(person)),
        "link_groups": menu.home_groups(person),
    }
    return render(request, "work/home.html", context)


@require_permission("request.create")
@require_GET
def quick_request(request: HttpRequest) -> HttpResponse:
    """The "+" of the bottom bar: the post's quick-report buttons, as a sheet (HTMX) or a page."""
    person = request.person  # type: ignore[attr-defined]
    buttons = buttons_for(routing.primary_position(person))
    if request.headers.get("HX-Request"):
        return render(request, "work/_quick_sheet.html", {"buttons": buttons})
    return render(request, "work/quick.html", {"buttons": buttons, "nav": "quick", **header_context(person)})


def _type_or_404(code: str) -> RequestType:
    rtype = RequestType.objects.filter(code=code, status="active").first()
    if rtype is None:
        raise Http404
    return rtype


def recent_places(person: Any, limit: int = 8) -> list[str]:
    """Places recently used by the person and the person's unit (a quick list; free text is always allowed)."""
    row = routing.primary_row(person)
    qs = Request.objects.exclude(place_text="")
    qs = qs.filter(unit_id=row.position.unit_id) if row else qs.filter(requester=person)
    places: list[str] = []
    for text in qs.order_by("-created_at").values_list("place_text", flat=True)[:200]:
        if text not in places:
            places.append(text)
        if len(places) >= limit:
            break
    return places


@require_permission("request.create")
def new_request(request: HttpRequest, code: str) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    rtype = _type_or_404(code)
    if rtype.action == TypeAction.FORMS:
        return redirect("forms_library")
    if request.method == "POST":
        return _submit(request, person, rtype)
    place = request.GET.get("place")
    if place is None:
        return render(
            request,
            "work/new_place.html",
            {"rtype": rtype, "places": recent_places(person), **header_context(person)},
        )
    return render(
        request,
        "work/new_details.html",
        {
            "rtype": rtype,
            "place": place.strip()[:200],
            "priorities": [Priority.NORMAL, Priority.IMPORTANT, Priority.URGENT],
            "client_uuid": uuid.uuid4(),
            **header_context(person),
        },
    )


def _submit(request: HttpRequest, person: Any, rtype: RequestType) -> HttpResponse:
    files = []
    try:
        for field_name, kind in MEDIA_FIELDS:
            upload = request.FILES.get(field_name)
            if upload:
                files.append(
                    store_upload(
                        owner=person,
                        data=upload.read(),
                        kind=kind,
                        purpose="request",
                        original_name=upload.name or "",
                    )
                )
    except FileRejectedError as exc:
        messages.error(request, str(exc))
        return redirect(f"{reverse('request_new', args=[rtype.code])}?place={request.POST.get('place', '')}")
    try:
        client_uuid = uuid.UUID(request.POST.get("client_uuid", ""))
    except ValueError:
        client_uuid = None
    try:
        req = flow.submit(
            person,
            flow.NewRequest(
                rtype=rtype,
                place=request.POST.get("place", ""),
                description=request.POST.get("description", ""),
                priority=request.POST.get("priority", rtype.default_priority),
                files=files,
                client_uuid=client_uuid,
            ),
        )
    except flow.FlowError as exc:
        messages.error(request, str(exc))
        return redirect("home")
    return redirect("request_sent", request_id=req.pk)


@require_login
@require_GET
def request_sent(request: HttpRequest, request_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    req = get_object_or_404(Request.objects.select_related("type"), pk=request_id, requester=person)
    return render(request, "work/sent.html", {"req": req, **header_context(person)})


@require_login
@require_GET
def my_requests_page(request: HttpRequest) -> HttpResponse:
    """«درخواست‌های من»: open ones first; a request whose whole process ended is in «بایگانی»."""
    person = request.person  # type: ignore[attr-defined]
    rows = list(Request.objects.filter(requester=person).select_related("type").order_by("-created_at")[:200])
    archived = [r for r in rows if r.status in ARCHIVED_REQUEST]
    return render(
        request,
        "work/my_requests.html",
        {
            "rows": [r for r in rows if r.status not in ARCHIVED_REQUEST],
            "archived": archived,
            "show_archive": request.GET.get("archive") == "1",
            "status_badge": STATUS_BADGE,
            "nav": "tasks",
            **header_context(person),
        },
    )


@require_login
@require_GET
def dashboard(request: HttpRequest) -> HttpResponse:
    """«داشبورد من» (section 6.2)."""
    from core.notification_views import fresh_work
    from work.dashboard import build

    person = request.person  # type: ignore[attr-defined]
    board = build(person)
    decorate(board.today)
    decorate(board.late)
    return render(
        request,
        "work/dashboard.html",
        {
            "board": board,
            "counts": board.counts,
            "fresh": fresh_work(person),
            "status_badge": STATUS_BADGE,
            "nav": "tasks",
            "next": "/dashboard/",
            **header_context(person),
        },
    )


@require_login
@require_GET
def my_summary(request: HttpRequest) -> HttpResponse:
    """«خلاصه کار من»: the person's own monthly and weekly numbers, tasks, to-dos and requests."""
    from work import stats, todos

    person = request.person  # type: ignore[attr-defined]
    summary = stats.for_person(person)
    open_todos, done_todos = todos.mine(person)
    tasks = decorate(my_open_tasks(person))
    return render(
        request,
        "work/summary.html",
        {
            "nav": "tasks",
            "s": summary,
            "paths": stats.chart_paths(summary.week),
            "tasks": tasks[:2],
            "task_count": len(tasks),
            "todos": (done_todos[:1] + open_todos)[:4],
            "requests": my_requests(person, limit=3),
            "status_badge": STATUS_BADGE,
            "can_request": can(person, "request.create"),
            **header_context(person),
        },
    )
