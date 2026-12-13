"""Pages of shift handover (section 12), delays and shift definitions."""

from __future__ import annotations

import datetime as dt
import uuid

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.activity import log_event, snapshot
from core.files import FileRejectedError, store_upload
from core.models import FileKind
from core.permissions import require_login, require_permission
from identity.linked import attach_people
from org.models import Shift
from shift import escalation, handover
from shift.models import DelayRecord, Handover, HandoverItem, HandoverReceipt, HandoverSection
from work.views import header_context


def _ctx(request: HttpRequest, **extra: object) -> dict[str, object]:
    return {"nav": "tasks", **header_context(request.person), **extra}  # type: ignore[attr-defined]


def _grouped(h: Handover) -> list[tuple[str, list[HandoverItem]]]:
    items = list(h.items.select_related("task", "request", "request__type", "voice_file"))
    return [(label, [i for i in items if i.section == value]) for value, label in HandoverSection.choices]


@require_login
@require_GET
def my_handover(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    open_rows = handover.my_open(person)
    for h in open_rows:
        handover.refresh_auto_items(h)
        h.sections = _grouped(h)  # type: ignore[attr-defined]
    recent = Handover.objects.filter(from_person=person, status__in=("submitted", "confirmed")).order_by(
        "-submitted_at"
    )[:5]
    return render(
        request,
        "shift/my_handover.html",
        _ctx(
            request,
            open_rows=open_rows,
            recent=recent,
            sections=HandoverSection.choices,
            is_shift_worker=bool(handover.shift_posts(person)),
            new_uuid=uuid.uuid4,
        ),
    )


def _own_handover(request: HttpRequest, handover_id: int) -> Handover:
    h = get_object_or_404(Handover, pk=handover_id)
    if h.from_person_id != request.person.pk:  # type: ignore[attr-defined]
        raise Http404
    return h


@require_login
@require_POST
def save_item(request: HttpRequest, handover_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    h = _own_handover(request, handover_id)
    raw = request.POST.get("item", "")
    item = HandoverItem.objects.filter(pk=int(raw), handover=h).first() if raw.isdigit() else None
    try:
        voice = None
        upload = request.FILES.get("voice")
        if upload:
            voice = store_upload(
                owner=person,
                data=upload.read(),
                kind=FileKind.VOICE,
                purpose="handover",
                original_name=upload.name or "",
            )
        handover.save_item(
            person,
            h,
            item=item,
            section=request.POST.get("section", HandoverSection.NOTES),
            text=request.POST.get("text", ""),
            voice=voice,
            is_open=request.POST.get("resolved") != "1",
        )
        messages.success(request, "ذخیره شد.")
    except (handover.HandoverError, FileRejectedError) as exc:
        messages.error(request, str(exc))
    return redirect(f"/handover/#h-{h.pk}")


@require_login
@require_POST
def submit(request: HttpRequest, handover_id: int) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    h = _own_handover(request, handover_id)
    try:
        client_uuid = uuid.UUID(request.POST.get("client_uuid", ""))
    except ValueError:
        client_uuid = None
    try:
        handover.submit(person, h, note=request.POST.get("note", ""), client_uuid=client_uuid)
        messages.success(request, "تحویل شیفت ثبت شد و برای شیفت بعد و سرپرست فرستاده شد.")
    except handover.HandoverError as exc:
        messages.error(request, str(exc))
    return redirect("my_handover")


@require_login
@require_GET
def received(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    unread = handover.unread_receipts(person)
    for r in unread:
        r.sections = _grouped(r.handover)  # type: ignore[attr-defined]
    recent = list(
        HandoverReceipt.objects.filter(to_person=person, read_at__isnull=False)
        .select_related("handover", "handover__shift")
        .order_by("-read_at")[:5]
    )
    attach_people([r.handover for r in recent], "from_person")
    return render(request, "shift/received.html", _ctx(request, unread=unread, recent=recent))


@require_login
@require_POST
def mark_read(request: HttpRequest, receipt_id: int) -> HttpResponse:
    receipt = get_object_or_404(HandoverReceipt, pk=receipt_id)
    try:
        handover.read(request.person, receipt)  # type: ignore[attr-defined]
        messages.success(request, "ثبت شد: خوانده شد.")
    except handover.HandoverError as exc:
        messages.error(request, str(exc))
    return redirect("handover_received")


@require_login
@require_GET
def detail(request: HttpRequest, handover_id: int) -> HttpResponse:
    h = get_object_or_404(Handover.objects.select_related("shift", "position"), pk=handover_id)
    if not handover.can_see(request.person, h):  # type: ignore[attr-defined]
        raise Http404
    attach_people([h], "from_person")
    receipts = attach_people(h.receipts.all(), "to_person")
    return render(request, "shift/detail.html", _ctx(request, h=h, sections=_grouped(h), receipts=receipts))


@require_login
@require_GET
def review(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    groups = handover.review_groups(person)
    delays = [
        d
        for d in attach_people(DelayRecord.objects.filter(status="open").order_by("-due_at")[:200], "person")
        if escalation.can_excuse(person, d)
    ]
    return render(request, "shift/review.html", _ctx(request, groups=groups, delays=delays))


@require_login
@require_POST
def confirm(request: HttpRequest) -> HttpResponse:
    try:
        handover.confirm_group(
            request.person,  # type: ignore[attr-defined]
            int(request.POST.get("unit", "0")),
            int(request.POST.get("shift", "0")),
            dt.date.fromisoformat(request.POST.get("date", "")),
        )
        messages.success(request, "فرم تحویل شیفت تأیید شد.")
    except (handover.HandoverError, ValueError) as exc:
        messages.error(request, str(exc) if isinstance(exc, handover.HandoverError) else "درخواست نامعتبر.")
    return redirect("handover_review")


@require_login
@require_POST
def followed_up(request: HttpRequest) -> HttpResponse:
    """«پیگیری شد»: stop repeated alerts to me about this item."""
    ref_type = request.POST.get("ref_type", "")
    raw = request.POST.get("ref_id", "")
    if (
        ref_type
        in {"shift.handover", "shift.handoverreceipt", "work.task", "work.request", "org.positionduty"}
        and raw.isdigit()
    ):
        escalation.acknowledge(request.person, ref_type, int(raw))  # type: ignore[attr-defined]
        messages.success(request, "ثبت شد: پیگیری شد.")
    back = request.POST.get("next", "")
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        return redirect(back)
    return redirect("handover_review")


@require_login
@require_POST
def excuse(request: HttpRequest, delay_id: int) -> HttpResponse:
    record = get_object_or_404(DelayRecord, pk=delay_id)
    try:
        escalation.excuse(request.person, record, request.POST.get("reason", ""))  # type: ignore[attr-defined]
        messages.success(request, "تأخیر «با دلیل» ثبت شد.")
    except escalation.EscalationError as exc:
        messages.error(request, str(exc))
    return redirect("handover_review")


@require_login
@require_GET
def my_delays(request: HttpRequest) -> HttpResponse:
    rows = handover.my_delays(request.person)  # type: ignore[attr-defined]
    return render(request, "shift/delays.html", _ctx(request, rows=rows))


# --- shift definitions (admin) --------------------------------------------------------------------

SHIFT_FIELDS = ["name", "start_time", "end_time", "crosses_midnight", "works_on_holidays", "status"]


@require_permission("settings.manage")
def shift_admin(request: HttpRequest) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    edit = None
    if request.GET.get("edit", "").isdigit():
        edit = Shift.objects.filter(pk=int(request.GET["edit"])).first()
    if request.method == "POST":
        raw = request.POST.get("id", "")
        shift = Shift.objects.filter(pk=int(raw)).first() if raw.isdigit() else None
        name = request.POST.get("name", "").strip()[:60]
        try:
            start = dt.time.fromisoformat(request.POST.get("start_time", ""))
            end = dt.time.fromisoformat(request.POST.get("end_time", ""))
        except ValueError:
            messages.error(request, "ساعت شروع و پایان را درست وارد کنید.")
            return redirect("shift_admin")
        if not name or Shift.objects.filter(name=name).exclude(pk=shift.pk if shift else 0).exists():
            messages.error(request, "نام شیفت خالی یا تکراری است.")
            return redirect("shift_admin")
        with transaction.atomic():
            before = snapshot(shift, SHIFT_FIELDS) if shift else None
            shift = shift or Shift()
            shift.name, shift.start_time, shift.end_time = name, start, end
            shift.crosses_midnight = end <= start
            shift.works_on_holidays = bool(request.POST.get("works_on_holidays"))
            shift.status = "active" if request.POST.get("active", "1") == "1" else "inactive"
            shift.save()
            log_event(
                "shift.updated" if before else "shift.created",
                actor=actor,
                obj=shift,
                before=before,
                after=snapshot(shift, SHIFT_FIELDS),
            )
        messages.success(request, "شیفت ذخیره شد.")
        return redirect("shift_admin")
    shifts = Shift.objects.order_by("status", "start_time")
    return render(request, "shift/admin_shifts.html", {"shifts": shifts, "edit": edit, "nav": "me"})
