"""Public announcement channel pages (map 9.2)."""

from __future__ import annotations

from datetime import datetime, time

from django.contrib import messages as flash
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from chat import announcements as svc
from chat.models import AnnouncementLevel, AnnouncementPoster
from chat.services import EMOJIS, ChatError, directory
from core.jalali import parse_user_date
from core.permissions import require_login, require_permission
from identity.models import Person
from org.models import Unit
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _safe_next(request: HttpRequest, default: str) -> str:
    nxt = request.POST.get("next", "")
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


@require_login
@require_GET
def announcement_list(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    rows = list(svc.visible(person).order_by("-published_at")[:50])
    done = svc.read_ids(person, [a.pk for a in rows])
    authors = directory(a.author_id for a in rows)
    for a in rows:
        a.is_read = a.pk in done or a.author_id == person.pk  # type: ignore[attr-defined]
        a.author_card = authors.get(a.author_id)  # type: ignore[attr-defined]
    return render(
        request,
        "chat/announcements.html",
        {
            "rows": rows,
            "can_post": svc.can_post(person),
            "can_grant": svc.can_grant(person),
            "levels": AnnouncementLevel.choices,
            "units": Unit.objects.filter(status="active", deleted_at__isnull=True).order_by("name"),
            "nav": "messages",
            **header_context(person),
        },
    )


@require_login
@require_POST
def announcement_new(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    try:
        ann = svc.publish(
            person,
            svc.NewAnnouncement(
                title=request.POST.get("title", ""),
                body=request.POST.get("body", ""),
                level=request.POST.get("level", AnnouncementLevel.NORMAL),
                requires_read_ack=bool(request.POST.get("requires_read_ack")),
                unit_ids=[int(u) for u in request.POST.getlist("units") if u.isdigit()],
                allow_comments=bool(request.POST.get("allow_comments")),
            ),
        )
    except ChatError as exc:
        flash.error(request, str(exc))
        return redirect("/announcements/")
    return redirect(f"/announcements/{ann.pk}/")


@require_login
@require_GET
def announcement_detail(request: HttpRequest, ann_id: int) -> HttpResponse:
    person = _person(request)
    try:
        ann = svc.get(person, ann_id)
    except ChatError:
        return render(request, "chat/not_found.html", {"nav": "messages"}, status=404)
    svc.opened(person, ann)
    is_manager = ann.author_id == person.pk or svc.can_post(person)
    report = svc.read_report(ann) if is_manager else None
    comments = list(ann.comments.filter(deleted_at__isnull=True).order_by("id"))
    people = directory([c.person_id for c in comments] + [ann.author_id])
    for c in comments:
        c.author_card = people.get(c.person_id)  # type: ignore[attr-defined]
    return render(
        request,
        "chat/announcement_detail.html",
        {
            "a": ann,
            "author": people.get(ann.author_id),
            "is_read": ann.pk in svc.read_ids(person, [ann.pk]),
            "report": report,
            "comments": comments,
            "emojis": EMOJIS,
            "reactions": svc.reaction_counts(ann),
            "nav": "messages",
            **header_context(person),
        },
    )


@require_login
@require_POST
def announcement_read(request: HttpRequest, ann_id: int) -> HttpResponse:
    person = _person(request)
    try:
        svc.mark_read(person, svc.get(person, ann_id))
    except ChatError as exc:
        flash.error(request, str(exc))
    return redirect(_safe_next(request, f"/announcements/{ann_id}/"))


@require_login
@require_POST
def announcement_comment(request: HttpRequest, ann_id: int) -> HttpResponse:
    person = _person(request)
    try:
        ann = svc.get(person, ann_id)
        if request.POST.get("emoji"):
            svc.react(person, ann, request.POST["emoji"])
        else:
            svc.comment(person, ann, request.POST.get("body", ""))
    except ChatError as exc:
        flash.error(request, str(exc))
    return redirect(f"/announcements/{ann_id}/")


def _end_of(day_text: str) -> datetime | None:
    day = parse_user_date(day_text) if day_text else None
    return timezone.make_aware(datetime.combine(day, time(23, 59))) if day else None


@require_permission("announce.grant")
def posters(request: HttpRequest) -> HttpResponse:
    """Grant or revoke posting permission (CEO and admin only; a grantee cannot pass it on)."""
    person = _person(request)
    if request.method == "POST":
        if request.POST.get("revoke", "").isdigit():
            row = AnnouncementPoster.objects.filter(pk=int(request.POST["revoke"])).first()
            if row is not None:
                svc.revoke(person, row)
                flash.success(request, "اجازه لغو شد.")
        else:
            ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
            try:
                for target in directory(ids).values():
                    svc.grant(
                        person,
                        target,
                        to_at=_end_of(request.POST.get("to", "")),
                        reason=request.POST.get("reason", ""),
                    )
                flash.success(request, "اجازه ثبت شد.")
            except (ChatError, ValueError) as exc:
                flash.error(request, str(exc))
        return redirect("/announcements/posters/")
    rows = list(AnnouncementPoster.objects.order_by("-created_at")[:100])
    people = directory([r.person_id for r in rows] + [r.granted_by_id for r in rows])
    for r in rows:
        r.person_card, r.granter_card = people.get(r.person_id), people.get(r.granted_by_id)  # type: ignore[attr-defined]
        r.active = r.revoked_at is None and (r.to_at is None or r.to_at > timezone.now())  # type: ignore[attr-defined]
    return render(request, "chat/posters.html", {"rows": rows, "nav": "messages", **header_context(person)})
