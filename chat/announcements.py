"""Public announcement channel (map 9.2).

Everyone reads (or the chosen units); only holders of `announce.public.post` (CEO, admin) post, plus
people with an active grant in announcement_posters. Only `announce.grant` holders grant or revoke;
a grantee never can. Every grant/revoke is audited. RLS (chat migration 0008) enforces the same.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from chat.models import (
    Announcement,
    AnnouncementComment,
    AnnouncementLevel,
    AnnouncementPoster,
    AnnouncementReaction,
    AnnouncementRead,
)
from chat.services import EMOJIS, ChatError, directory
from core.activity import log_event
from core.config import get_int
from core.notifications import notify
from identity.models import Person, PersonStatus
from org.access import can


def active_grants() -> QuerySet[AnnouncementPoster]:
    now = timezone.now()
    return AnnouncementPoster.objects.filter(revoked_at__isnull=True, from_at__lte=now).filter(
        Q(to_at__isnull=True) | Q(to_at__gt=now)
    )


def can_post(person: Person) -> bool:
    if person is None or not person.is_active:
        return False
    return can(person, "announce.public.post") or active_grants().filter(person=person).exists()


def can_grant(person: Person) -> bool:
    return person is not None and person.is_active and can(person, "announce.grant")


# --- grants ---------------------------------------------------------------------------------------


def grant(
    actor: Person,
    person: Person,
    *,
    to_at: datetime | None = None,
    from_at: datetime | None = None,
    reason: str = "",
) -> AnnouncementPoster:
    if not can_grant(actor):
        raise ChatError("فقط مدیرعامل یا ادمین اجازه ارسال می‌دهد.")
    if person.pk == actor.pk:
        raise ChatError("به خودتان نمی‌توانید اجازه بدهید.")
    start = from_at or timezone.now()
    if to_at is not None and to_at <= start:
        raise ChatError("پایان اجازه باید بعد از شروع آن باشد.")
    with transaction.atomic():
        row = AnnouncementPoster.objects.create(
            person=person, granted_by=actor, from_at=start, to_at=to_at, reason=reason[:300]
        )
        log_event(
            "announce.grant",
            actor=actor,
            obj=row,
            after={"person_id": person.pk, "from": start, "to": to_at, "reason": reason[:300]},
        )
        notify(person, "announcement.grant", ref=row)
    return row


def revoke(actor: Person, row: AnnouncementPoster) -> None:
    if not can_grant(actor):
        raise ChatError("فقط مدیرعامل یا ادمین اجازه را لغو می‌کند.")
    if row.revoked_at is not None:
        return
    with transaction.atomic():
        row.revoked_at, row.revoked_by = timezone.now(), actor
        row.save(update_fields=["revoked_at", "revoked_by", "updated_at"])
        log_event("announce.revoke", actor=actor, obj=row, before={"person_id": row.person_id})


# --- audience -------------------------------------------------------------------------------------


def _with_sub_units(unit_ids: list[int]) -> list[int]:
    from org.models import Unit

    found = set(unit_ids)
    frontier = list(unit_ids)
    while frontier:
        children = list(Unit.objects.filter(parent_id__in=frontier).values_list("id", flat=True))
        frontier = [c for c in children if c not in found]
        found.update(frontier)
    return sorted(found)


def audience_ids(ann: Announcement) -> list[int]:
    from core.rls import system_context
    from org.models import PersonPosition

    with system_context():
        if ann.target.get("all"):
            return list(
                Person.objects.filter(status=PersonStatus.ACTIVE, deleted_at__isnull=True).values_list(
                    "id", flat=True
                )
            )
        today = timezone.localdate()
        rows = PersonPosition.objects.filter(
            Q(ends_on__isnull=True) | Q(ends_on__gte=today),
            starts_on__lte=today,
            position__unit_id__in=ann.unit_ids,
            person__status=PersonStatus.ACTIVE,
        )
        return sorted(set(rows.values_list("person_id", flat=True)))


@dataclass
class NewAnnouncement:
    title: str
    body: str
    level: str = AnnouncementLevel.NORMAL
    requires_read_ack: bool = False
    unit_ids: list[int] | None = None  # None/empty = everyone
    allow_comments: bool = False


def publish(actor: Person, data: NewAnnouncement) -> Announcement:
    if not can_post(actor):
        raise ChatError("فقط مدیرعامل، ادمین یا افراد دارای اجازه در کانال عمومی می‌نویسند.")
    title, body = data.title.strip()[:200], data.body.strip()
    if not title or not body:
        raise ChatError("عنوان و متن اعلان را بنویسید.")
    if data.level not in AnnouncementLevel.values:
        raise ChatError("سطح اعلان نامعتبر است.")
    units = sorted({int(u) for u in data.unit_ids or []})
    target: dict[str, Any] = {"units": units} if units else {"all": True}
    with transaction.atomic():
        ann = Announcement.objects.create(
            author=actor,
            title=title,
            body=body,
            level=data.level,
            requires_read_ack=data.requires_read_ack,
            target=target,
            unit_ids=_with_sub_units(units) if units else [],
            allow_comments=data.allow_comments,
        )
        log_event(
            "announce.published",
            actor=actor,
            obj=ann,
            after={
                "level": ann.level,
                "ack": ann.requires_read_ack,
                "target": target,
                "comments": ann.allow_comments,
            },
        )
        for pid in audience_ids(ann):
            if pid != actor.pk:
                notify(pid, "announcement.new", ref=ann, level=ann.level)
    return ann


# --- reading --------------------------------------------------------------------------------------


def visible(person: Person) -> QuerySet[Announcement]:
    """Announcements for this person: everyone's, or for one of the person's units (RLS agrees)."""
    from org.models import PersonPosition

    today = timezone.localdate()
    my_units = PersonPosition.objects.filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=today), person=person, starts_on__lte=today
    ).values_list("position__unit_id", flat=True)
    return Announcement.objects.filter(withdrawn_at__isnull=True).filter(
        Q(target__all=True) | Q(unit_ids__overlap=list(my_units)) | Q(author=person)
    )


def get(person: Person, ann_id: int) -> Announcement:
    ann = visible(person).filter(pk=ann_id).first()
    if ann is None and can_post(person):
        ann = Announcement.objects.filter(pk=ann_id).first()
    if ann is None:
        raise ChatError("اعلان پیدا نشد.")
    return ann


def read_ids(person: Person, ids: list[int]) -> set[int]:
    return set(
        AnnouncementRead.objects.filter(
            person=person, announcement_id__in=ids, read_at__isnull=False
        ).values_list("announcement_id", flat=True)
    )


def mark_read(person: Person, ann: Announcement) -> None:
    """«خواندم» (or opening an announcement that needs no confirmation)."""
    with transaction.atomic():
        row, _ = AnnouncementRead.objects.get_or_create(announcement=ann, person=person)
        if row.read_at is None:
            row.read_at = timezone.now()
            row.save(update_fields=["read_at"])
            log_event("announce.read", actor=person, obj=ann)


def opened(person: Person, ann: Announcement) -> None:
    if not ann.requires_read_ack:
        mark_read(person, ann)


def unread_for(person: Person) -> list[Announcement]:
    rows = list(visible(person).exclude(author=person).order_by("-published_at")[:20])
    done = read_ids(person, [a.pk for a in rows])
    return [a for a in rows if a.pk not in done]


def read_report(ann: Announcement) -> tuple[list[tuple[Person, datetime]], list[Person]]:
    """«چه کسی خوانده» and «چه کسی نخوانده» for the author and posters."""
    audience = audience_ids(ann)
    reads: dict[int, datetime] = {
        pid: at
        for pid, at in AnnouncementRead.objects.filter(announcement=ann).values_list("person_id", "read_at")
        if at is not None
    }
    people = directory(audience)
    read = sorted(((people[p], reads[p]) for p in audience if p in reads and p in people), key=lambda x: x[1])
    unread = sorted(
        (people[p] for p in audience if p not in reads and p in people and p != ann.author_id),
        key=lambda p: p.last_name,
    )
    return read, unread


def comment(person: Person, ann: Announcement, body: str) -> AnnouncementComment:
    if not ann.allow_comments:
        raise ChatError("نظر برای این اعلان بسته است.")
    text = (body or "").strip()[:1000]
    if not text:
        raise ChatError("متن نظر خالی است.")
    with transaction.atomic():
        row = AnnouncementComment.objects.create(announcement=ann, person=person, body=text)
        log_event("announce.commented", actor=person, obj=ann)
    return row


def react(person: Person, ann: Announcement, emoji: str) -> None:
    if emoji not in EMOJIS:
        raise ChatError("این واکنش مجاز نیست.")
    with transaction.atomic():
        row = AnnouncementReaction.objects.filter(announcement=ann, person=person, emoji=emoji).first()
        if row is None:
            AnnouncementReaction.objects.create(announcement=ann, person=person, emoji=emoji)
        else:
            row.removed_at = None if row.removed_at else timezone.now()
            row.save(update_fields=["removed_at"])
        log_event("announce.reacted", actor=person, obj=ann, after={"emoji": emoji})


# --- reminders (Celery) ---------------------------------------------------------------------------


def send_reminders(now: datetime | None = None) -> int:
    """Remind those who have not pressed «خواندم» on announcements that need it."""
    now = now or timezone.now()
    gap = timedelta(hours=get_int("announce.reminder_hours"))
    max_n = get_int("announce.reminder_max")
    sent = 0
    for ann in Announcement.objects.filter(
        requires_read_ack=True, withdrawn_at__isnull=True, published_at__lte=now - gap
    ):
        rows = {r.person_id: r for r in AnnouncementRead.objects.filter(announcement=ann)}
        for pid in audience_ids(ann):
            if pid == ann.author_id:
                continue
            row = rows.get(pid)
            if row is not None and (row.read_at or row.reminders >= max_n):
                continue
            if row is not None and row.last_reminder_at and row.last_reminder_at > now - gap:
                continue
            with transaction.atomic():
                row = row or AnnouncementRead.objects.create(announcement=ann, person_id=pid)
                row.reminders += 1
                row.last_reminder_at = now
                row.save(update_fields=["reminders", "last_reminder_at"])
                notify(pid, "announcement.reminder", ref=ann, level=ann.level)
            sent += 1
    return sent


def reaction_counts(ann: Announcement) -> list[tuple[str, int]]:
    from django.db.models import Count

    rows = (
        AnnouncementReaction.objects.filter(announcement=ann, removed_at__isnull=True)
        .values("emoji")
        .annotate(n=Count("id"))
        .order_by("emoji")
    )
    return [(r["emoji"], r["n"]) for r in rows]


def level_badge(level: str) -> tuple[str, str]:
    """(status kind, icon) for color + icon + word."""
    return {"urgent": ("urgent", "alert"), "important": ("warn", "alert")}.get(
        level, ("neutral", "megaphone")
    )
