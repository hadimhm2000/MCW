"""Pages for duties (section 8.1) and «همکاران من» (section 8.3)."""

from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from core.jalali import parse_user_date
from core.permissions import require_login, require_permission
from identity.linked import active_people
from identity.models import Person
from org.models import DutyAck, DutyFrequency, Position, PositionDuty
from work import colleagues, duties, routing
from work.models import Colleague
from work.views import header_context

# --- duties ---------------------------------------------------------------------------------------


@require_login
@require_GET
def my_duties(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    rows = duties.my_duties(person)
    acks = {(a.duty_id, a.version): a for a in DutyAck.objects.filter(person=person, duty__in=rows)}
    unseen = 0
    for d in rows:
        ack = acks.get((d.pk, d.version))
        d.ack = ack  # type: ignore[attr-defined]
        d.seen = ack is not None  # type: ignore[attr-defined]
        d.late = duties.is_late(d, ack)  # type: ignore[attr-defined]
        unseen += 0 if d.seen else 1  # type: ignore[attr-defined]
    return render(
        request, "work/duties.html", {"rows": rows, "unseen": unseen, "nav": "me", **header_context(person)}
    )


@require_login
@require_POST
def duty_ack(request: HttpRequest, duty_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    duty = get_object_or_404(PositionDuty, pk=duty_id)
    try:
        duties.acknowledge(person, duty)
    except duties.DutyError as exc:
        messages.error(request, str(exc))
    return redirect("my_duties")


@require_login
@require_POST
def duty_done(request: HttpRequest, duty_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    duty = get_object_or_404(PositionDuty, pk=duty_id)
    try:
        duties.finish(person, duty, request.POST.get("note", ""))
        messages.success(request, "ثبت شد: اتمام انجام کار.")
    except duties.DutyError as exc:
        messages.error(request, str(exc))
    return redirect("my_duties")


@require_permission("duty.assign")
@require_GET
def team_duties(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    positions = duties.team_positions(person)
    by_position: dict[int, list[PositionDuty]] = {}
    for d in PositionDuty.objects.filter(position__in=positions, deleted_at__isnull=True).order_by("title"):
        by_position.setdefault(d.position_id, []).append(d)
    for p in positions:
        p.duty_rows = by_position.get(p.pk, [])  # type: ignore[attr-defined]
        for d in p.duty_rows:  # type: ignore[attr-defined]
            d.holder_rows = [  # who received it, who finished it
                {"person": person_, "ack": ack, "late": duties.is_late(d, ack)}
                for person_, ack in duties.holder_status(d)
            ]
    return render(
        request,
        "work/duties_team.html",
        {
            "positions": positions,
            "missing": duties.unacknowledged(person),
            "nav": "me",
            **header_context(person),
        },
    )


def _form_data(request: HttpRequest, position: Position) -> duties.DutyData:
    person_id = request.POST.get("person", "")
    person = None
    if person_id.isdigit():
        person = Person.objects.filter(pk=int(person_id)).first()
    return duties.DutyData(
        title=request.POST.get("title", ""),
        description=request.POST.get("description", ""),
        frequency=request.POST.get("frequency", DutyFrequency.NONE),
        needs_approval=bool(request.POST.get("needs_approval")),
        person=person,
        starts_on=_date(request.POST.get("starts_on", ""), "تاریخ شروع"),
        due_on=_date(request.POST.get("due_on", ""), "مهلت اتمام"),
        note=request.POST.get("note", ""),
    )


def _date(text: str, label: str) -> date | None:
    if not text.strip():
        return None
    try:
        return parse_user_date(text)
    except ValueError as exc:
        raise duties.DutyError(f"«{label}»: {exc}") from None


@require_permission("duty.assign")
def duty_edit(request: HttpRequest, duty_id: int | None = None) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    duty = get_object_or_404(PositionDuty, pk=duty_id) if duty_id else None
    position: Position | None
    if duty is not None:
        position = duty.position
    else:
        raw = request.GET.get("position") or request.POST.get("position", "")
        position = get_object_or_404(Position, pk=int(raw)) if raw.isdigit() else None
    if position is None or not duties.can_manage(actor, position):
        raise Http404
    error = ""
    if request.method == "POST":
        try:
            duties.save_duty(actor, position, _form_data(request, position), duty)
            messages.success(request, "وظیفه ذخیره شد و به افراد پست اطلاع داده شد.")
            return redirect("team_duties")
        except duties.DutyError as exc:
            error = str(exc)
    return render(
        request,
        "work/duty_form.html",
        {
            "duty": duty,
            "position": position,
            "people": routing.people_for_position(position),
            "frequencies": DutyFrequency.choices,
            "history": duties.history(duty) if duty else [],
            "error": error,
            "nav": "me",
            **header_context(actor),
        },
    )


@require_permission("duty.assign")
@require_POST
def duty_toggle(request: HttpRequest, duty_id: int) -> HttpResponse:
    duty = get_object_or_404(PositionDuty, pk=duty_id)
    try:
        duties.set_active(request.person, duty, request.POST.get("active") == "1")  # type: ignore[attr-defined]
    except duties.DutyError as exc:
        messages.error(request, str(exc))
    return redirect("team_duties")


# --- colleagues -----------------------------------------------------------------------------------


@require_login
def colleague_list(request: HttpRequest) -> HttpResponse:
    from identity.people import search_people

    person = request.person  # type: ignore[attr-defined]
    if request.method == "POST":
        pid = int(request.POST.get("person", "0") or 0)
        target = active_people([pid]).get(pid)
        if target is None:
            messages.error(request, "فرد پیدا نشد.")
        else:
            try:
                row = colleagues.request(person, target)
                if row.status == "approved":
                    messages.info(request, "این فرد از قبل همکار شماست.")
                else:
                    messages.success(
                        request, "درخواست فرستاده شد؛ پس از تأیید سرپرست‌ها به فهرست اضافه می‌شود."
                    )
            except colleagues.ColleagueError as exc:
                messages.error(request, str(exc))
        return redirect("colleagues")
    query = request.GET.get("q", "").strip()
    mine = colleagues.my_colleagues(person)
    known = {e.person.pk for e in mine} | {person.pk}
    results = [c for c in search_people(query, limit=20) if c.id not in known] if query else []
    return render(
        request,
        "work/colleagues.html",
        {
            "entries": mine,
            "pending": colleagues.my_requests(person),
            "approvals": colleagues.pending_for(person),
            "query": query,
            "results": results,
            "nav": "me",
            **header_context(person),
        },
    )


@require_login
@require_POST
def colleague_decide(request: HttpRequest, row_id: int) -> HttpResponse:
    row = get_object_or_404(Colleague, pk=row_id)
    try:
        colleagues.decide(request.person, row, request.POST.get("decision") == "approve")  # type: ignore[attr-defined]
        messages.success(request, "ثبت شد.")
    except colleagues.ColleagueError as exc:
        messages.error(request, str(exc))
    return redirect("colleagues")
