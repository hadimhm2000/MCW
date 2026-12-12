"""Shared multi-person task pages (map 8.2)."""

from __future__ import annotations

from datetime import datetime, time

from django.contrib import messages as flash
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from chat.services import directory
from core.jalali import parse_user_date
from core.permissions import require_login, require_permission
from identity.models import Person
from org.access import can
from work import collab
from work.models import CollabItem, CollabMember, CollabProject, ColleagueStatus
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _project(person: Person, project_id: int) -> tuple[CollabProject | None, str]:
    project = CollabProject.objects.filter(pk=project_id).first()
    if project is None:
        return None, ""
    return project, collab.access(person, project)


@require_login
@require_GET
def collab_list(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    rows = list(collab.mine(person).order_by("-created_at")[:50])
    for p in rows:
        p.percent = collab.progress(p)  # type: ignore[attr-defined]
    return render(
        request,
        "work/collab_list.html",
        {
            "rows": rows,
            "pending": collab.pending_for(person),
            "can_create": can(person, "collab.create"),
            "nav": "tasks",
            **header_context(person),
        },
    )


@require_permission("collab.create")
def collab_new(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        due = None
        try:
            if request.POST.get("due"):
                due = timezone.make_aware(datetime.combine(parse_user_date(request.POST["due"]), time(16, 0)))
            ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
            project = collab.create(
                person,
                collab.NewCollab(
                    title=request.POST.get("title", ""),
                    goal=request.POST.get("goal", ""),
                    due_at=due,
                    people=list(directory(ids).values()),
                ),
            )
        except (collab.CollabError, ValueError) as exc:
            flash.error(request, str(exc))
        else:
            flash.success(request, "کار مشترک ثبت شد و برای تأیید سرپرست‌ها فرستاده شد.")
            return redirect(f"/collab/{project.pk}/")
    return render(request, "work/collab_new.html", {"nav": "tasks", **header_context(person)})


@require_login
@require_GET
def collab_page(request: HttpRequest, project_id: int) -> HttpResponse:
    person = _person(request)
    project, level = _project(person, project_id)
    if project is None or not level:
        return render(request, "chat/not_found.html", {"nav": "tasks"}, status=404)
    members = list(project.members.exclude(status=ColleagueStatus.REJECTED).order_by("id"))
    items = list(project.items.order_by("id"))
    people = directory([m.person_id for m in members] + [project.creator_id])
    for m in members:
        m.card = people.get(m.person_id)  # type: ignore[attr-defined]
        m.items = [i for i in items if i.person_id == m.person_id]  # type: ignore[attr-defined]
        m.decidable = collab.can_decide(person, m)  # type: ignore[attr-defined]
    files = []
    if level == "member" and project.chat_channel_id:
        from chat.models import MessageFile

        files = list(
            MessageFile.objects.filter(message__channel_id=project.chat_channel_id, expired_at__isnull=True)
            .select_related("file")
            .order_by("-id")[:20]
        )
    return render(
        request,
        "work/collab_page.html",
        {
            "p": project,
            "level": level,
            "creator": people.get(project.creator_id),
            "members": members,
            "percent": collab.progress(project),
            "files": files,
            "history": collab.history(project),
            "item_labels": collab.ITEM_LABELS,
            "transitions": {k: sorted(v) for k, v in collab.ITEM_TRANSITIONS.items()},
            "nav": "tasks",
            **header_context(person),
        },
    )


@require_permission("colleague.approve")
@require_GET
def collab_approvals(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    rows = collab.pending_for(person)
    people = directory([r.person_id for r in rows])
    for r in rows:
        r.card = people.get(r.person_id)  # type: ignore[attr-defined]
    return render(
        request, "work/collab_approvals.html", {"rows": rows, "nav": "tasks", **header_context(person)}
    )


@require_permission("colleague.approve")
@require_POST
def collab_decide(request: HttpRequest, member_id: int) -> HttpResponse:
    person = _person(request)
    row = CollabMember.objects.filter(pk=member_id).select_related("project").first()
    if row is None:
        flash.error(request, "پیدا نشد.")
    else:
        try:
            collab.decide(person, row, request.POST.get("decision") == "approve")
        except collab.CollabError as exc:
            flash.error(request, str(exc))
    nxt = request.POST.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/collab/approvals/")


@require_login
@require_POST
def collab_action(request: HttpRequest, project_id: int, action: str) -> HttpResponse:
    person = _person(request)
    project, level = _project(person, project_id)
    if project is None or not level:
        return redirect("/collab/")
    try:
        if action == "item":
            collab.add_item(person, project, request.POST.get("title", ""))
        elif action == "status":
            item = CollabItem.objects.filter(
                pk=int(request.POST.get("item", "0") or 0), project=project
            ).first()
            if item is None:
                raise collab.CollabError("کار پیدا نشد.")
            collab.set_item_status(person, item, request.POST.get("to", ""))
        elif action == "close":
            collab.close(person, project)
        elif action == "suggest":
            ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
            for target in directory(ids).values():
                collab.suggest(person, project, target)
        elif action == "invite":
            from identity import mfa

            created = collab.invite(person, project)
            url = request.build_absolute_uri(f"/i/{created.token}/")
            return render(
                request,
                "work/collab_invite.html",
                {"p": project, "url": url, "qr": mfa.qr_svg(url), "nav": "tasks", **header_context(person)},
            )
    except (collab.CollabError, ValueError) as exc:
        flash.error(request, str(exc))
    return redirect(f"/collab/{project.pk}/")
