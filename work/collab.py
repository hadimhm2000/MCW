"""Shared multi-person task (map 8.2, request 15).

pending --(creator's supervisor approves the creator)--> active --(creator closes)--> done
Each other member joins only when his/her own supervisor approves. On activation a dedicated chat
channel (kind collab) is created; approved members are added to it. Every member reports only
his/her own items; supervisors of members see the page read-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from core.activity import log_event, snapshot
from core.notifications import notify
from identity.linked import attach_people
from identity.models import Person
from org.access import can
from work import routing
from work.models import CollabItem, CollabMember, CollabProject, CollabStatus, ColleagueStatus, TaskStatus


class CollabError(ValueError):
    """User-facing (Persian) refusal."""


# explicit state machines (AGENTS.md rule 7)
PROJECT_TRANSITIONS: dict[str, set[str]] = {
    CollabStatus.PENDING: {CollabStatus.ACTIVE, CollabStatus.DONE},
    CollabStatus.ACTIVE: {CollabStatus.DONE},
    CollabStatus.DONE: set(),
}
ITEM_TRANSITIONS: dict[str, set[str]] = {
    TaskStatus.ASSIGNED: {TaskStatus.IN_PROGRESS, TaskStatus.DONE},
    TaskStatus.IN_PROGRESS: {TaskStatus.DONE, TaskStatus.ASSIGNED},
    TaskStatus.DONE: {TaskStatus.IN_PROGRESS},
}
ITEM_STATUSES = (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS, TaskStatus.DONE)
ITEM_LABELS = {
    TaskStatus.ASSIGNED: "شروع نشده",
    TaskStatus.IN_PROGRESS: "در حال انجام",
    TaskStatus.DONE: "انجام شد",
}


def _move_project(actor: Person | None, project: CollabProject, to: str) -> None:
    if to not in PROJECT_TRANSITIONS[project.status]:
        raise CollabError("این تغییر وضعیت مجاز نیست.")
    before = snapshot(project, ["status"])
    project.status = to
    project.save(update_fields=["status", "updated_at"])
    log_event(f"collab.{to}", actor=actor, obj=project, before=before, after={"status": to})


@dataclass
class NewCollab:
    title: str
    goal: str = ""
    due_at: datetime | None = None
    people: list[Person] | None = None
    roles: dict[int, str] | None = None


def create(creator: Person, data: NewCollab) -> CollabProject:
    if not can(creator, "collab.create"):
        raise CollabError("اجازه ساخت کار مشترک را ندارید.")
    title = data.title.strip()[:200]
    if not title:
        raise CollabError("عنوان کار مشترک را بنویسید.")
    with transaction.atomic():
        project = CollabProject.objects.create(
            title=title, goal=data.goal.strip(), creator=creator, due_at=data.due_at
        )
        log_event("collab.created", actor=creator, obj=project, after={"title_len": len(title)})
        roles = data.roles or {}
        _suggest(creator, project, creator, roles.get(creator.pk, "سازنده"))
        for person in data.people or []:
            if person.pk != creator.pk:
                _suggest(creator, project, person, roles.get(person.pk, ""))
    return project


def _suggest(actor: Person, project: CollabProject, person: Person, role: str = "") -> CollabMember:
    row, created = CollabMember.objects.get_or_create(
        project=project, person=person, defaults={"role": role[:60]}
    )
    if created:
        log_event("collab.member.suggested", actor=actor, obj=project, after={"person_id": person.pk})
        for approver in routing.supervisor_of(person).people:
            notify(approver, "collab.approval_needed", ref=project)
    return row


def suggest(actor: Person, project: CollabProject, person: Person, role: str = "") -> CollabMember:
    if not is_member(actor, project):
        raise CollabError("فقط اعضای کار مشترک فرد پیشنهاد می‌دهند.")
    if project.status == CollabStatus.DONE:
        raise CollabError("این کار مشترک بسته شده است.")
    with transaction.atomic():
        return _suggest(actor, project, person, role)


def can_decide(approver: Person, row: CollabMember) -> bool:
    attach_people([row], "person")
    return (
        row.status == ColleagueStatus.PENDING
        and can(approver, "colleague.approve")
        and routing.acts_for(approver, routing.supervisor_of(row.person))
    )


def pending_for(approver: Person) -> list[CollabMember]:
    rows = CollabMember.objects.filter(
        status=ColleagueStatus.PENDING, project__status__in=["pending", "active"]
    )
    return [r for r in attach_people(rows.select_related("project"), "person") if can_decide(approver, r)]


def decide(approver: Person, row: CollabMember, approve: bool) -> CollabMember:
    """A supervisor approves (or rejects) his/her own person. A member never joins without it."""
    if not can_decide(approver, row):
        raise CollabError("تأیید این عضو با شما نیست.")
    project = row.project
    with transaction.atomic():
        row.status = ColleagueStatus.APPROVED if approve else ColleagueStatus.REJECTED
        row.approved_by, row.approved_at = approver, timezone.now()
        row.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
        log_event(
            "collab.member.approved" if approve else "collab.member.rejected",
            actor=approver,
            obj=project,
            after={"person_id": row.person_id},
        )
        from core.rls import system_context

        if row.person_id == project.creator_id:
            with system_context():  # the approver is checked above; the row belongs to the creator
                if approve and project.status == CollabStatus.PENDING:
                    _move_project(approver, project, CollabStatus.ACTIVE)
                    _open_channel(project)
                elif not approve:
                    _move_project(approver, project, CollabStatus.DONE)
        elif approve and project.status == CollabStatus.ACTIVE:
            _join_channel(project, row.person)
        notify(row.person, "collab.approved" if approve else "collab.rejected", ref=project)
    return row


def _open_channel(project: CollabProject) -> None:
    """Connection point left in phase 2: the shared task gets its own chat channel."""
    from chat import services as chat
    from chat.models import ChannelKind
    from core.rls import system_context

    with system_context():
        channel = chat.create_channel(
            project.creator, None, project.title, kind=ChannelKind.COLLAB, system=True
        )
        project.chat_channel_id = channel.pk
        project.save(update_fields=["chat_channel_id", "updated_at"])
    for row in project.members.filter(status=ColleagueStatus.APPROVED).exclude(person_id=project.creator_id):
        _join_channel(project, row.person)


def _join_channel(project: CollabProject, person: Person) -> None:
    from chat import services as chat
    from chat.models import Channel, MemberRole
    from core.rls import system_context

    if not project.chat_channel_id:
        return
    with system_context():
        channel = Channel.objects.get(pk=project.chat_channel_id)
        chat._put_member(project.creator, channel, person, MemberRole.MEMBER)


# --- access ---------------------------------------------------------------------------------------


def is_member(person: Person, project: CollabProject) -> bool:
    return project.members.filter(person=person, status=ColleagueStatus.APPROVED).exists()


def is_supervisor_viewer(person: Person, project: CollabProject) -> bool:
    """Supervisors of approved members (or of suggested ones, to decide) see the page read-only."""
    for row in attach_people(project.members.exclude(status=ColleagueStatus.REJECTED), "person"):
        if routing.acts_for(person, routing.supervisor_of(row.person)):
            return True
    return False


def access(person: Person, project: CollabProject) -> str:
    """'member' (writes own items), 'viewer' (read-only) or '' (no access)."""
    if is_member(person, project):
        return "member"
    if project.creator_id == person.pk or is_supervisor_viewer(person, project):
        return "viewer"
    return ""


def mine(person: Person) -> QuerySet[CollabProject]:
    return CollabProject.objects.filter(
        Q(creator=person) | Q(members__person=person, members__status=ColleagueStatus.APPROVED)
    ).distinct()


# --- items ----------------------------------------------------------------------------------------


def add_item(person: Person, project: CollabProject, title: str) -> CollabItem:
    if project.status != CollabStatus.ACTIVE or not is_member(person, project):
        raise CollabError("فقط اعضای کار مشترک فعال، کار خود را ثبت می‌کنند.")
    title = title.strip()[:200]
    if not title:
        raise CollabError("عنوان کار را بنویسید.")
    with transaction.atomic():
        item = CollabItem.objects.create(project=project, person=person, title=title)
        log_event("collab.item.created", actor=person, obj=item, after={"project": project.pk})
    return item


def set_item_status(person: Person, item: CollabItem, to: str) -> CollabItem:
    """Each member sets the status of his/her OWN part only."""
    if item.person_id != person.pk:
        raise CollabError("هر عضو فقط وضعیت کار خودش را تغییر می‌دهد.")
    if item.project.status != CollabStatus.ACTIVE:
        raise CollabError("این کار مشترک فعال نیست.")
    if to not in ITEM_TRANSITIONS.get(item.status, set()):
        raise CollabError("این تغییر وضعیت مجاز نیست.")
    with transaction.atomic():
        before = snapshot(item, ["status"])
        item.status = to
        item.done_at = timezone.now() if to == TaskStatus.DONE else None
        item.save(update_fields=["status", "done_at", "updated_at"])
        log_event("collab.item.status", actor=person, obj=item, before=before, after={"status": to})
    return item


def progress(project: CollabProject) -> int:
    items = project.items.all()
    total = items.count()
    return round(100 * items.filter(status=TaskStatus.DONE).count() / total) if total else 0


def close(person: Person, project: CollabProject) -> None:
    """Only the creator closes the whole shared task; its channel becomes read-only."""
    if project.creator_id != person.pk:
        raise CollabError("فقط سازنده کار مشترک را می‌بندد.")
    from chat.models import Channel

    with transaction.atomic():
        _move_project(person, project, CollabStatus.DONE)
        if project.chat_channel_id:
            Channel.objects.filter(pk=project.chat_channel_id).update(archived_at=timezone.now())
        for row in project.members.filter(status=ColleagueStatus.APPROVED).exclude(person=person):
            notify(row.person_id, "collab.closed", ref=project)


def invite(actor: Person, project: CollabProject) -> Any:
    from identity import invites
    from identity.models import InvitePurpose

    if not is_member(actor, project) or project.status == CollabStatus.DONE:
        raise CollabError("فقط اعضای کار مشترک دعوت می‌کنند.")
    try:
        return invites.create_invite(
            actor=actor, purpose=InvitePurpose.JOIN_COLLAB, target_type="collab", target_id=str(project.pk)
        )
    except invites.InviteError as exc:
        raise CollabError(str(exc)) from exc


def from_invite(link: Any, person: Person, invite_request: Any) -> None:
    """Using a «پیوستن به کار مشترک» link only suggests the person: his/her supervisor still approves."""
    from core.rls import system_context

    project = (
        CollabProject.objects.filter(pk=int(link.target_id)).first()
        if str(link.target_id).isdigit()
        else None
    )
    if project is None or project.status == CollabStatus.DONE:
        return
    with system_context():
        _suggest(person, project, person)


HISTORY_LABELS = {
    "collab.created": "ساخت کار مشترک",
    "collab.member.suggested": "پیشنهاد عضو",
    "collab.member.approved": "تأیید عضو",
    "collab.member.rejected": "رد عضو",
    "collab.active": "فعال شد",
    "collab.done": "بسته شد",
    "collab.item.created": "ثبت کار عضو",
    "collab.item.status": "تغییر وضعیت کار",
}


def history(project: CollabProject) -> list[Any]:
    from core.models import ActivityEvent

    item_ids = [str(i) for i in project.items.values_list("id", flat=True)]
    rows = list(
        ActivityEvent.objects.filter(
            Q(object_type="work.collabproject", object_id=str(project.pk))
            | Q(object_type="work.collabitem", object_id__in=item_ids)
        ).order_by("at")
    )
    for e in rows:
        e.label = HISTORY_LABELS.get(e.action, e.action)  # type: ignore[attr-defined]
    return rows
