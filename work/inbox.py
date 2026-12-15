"""Everything that waits for the person's own decision or confirmation, in one list for «کارها».

Each module keeps its own rules; this file only asks them «what is waiting for this person?»
(form approvals such as a leave request, colleague and shared-work memberships, shift handovers to
read, changed duties to acknowledge, finished requests to confirm). Work requests and returned tasks
have their own cards on the page (work.flow.pending_approvals / returned_tasks).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from identity.models import Person


@dataclass
class Item:
    title: str
    subtitle: str
    url: str
    badge: str  # status_badge kind
    badge_text: str
    when: datetime | None = None


def _forms(person: Person) -> list[Item]:
    from forms.submissions import pending_for

    items = []
    for step in pending_for(person):
        sub = step.submission
        seen_only = step.mode == "seen"
        items.append(
            Item(
                title=sub.form_version.form.title,
                subtitle=f"{sub.submitter.full_name} · شماره {sub.number}",
                url=f"/forms/s/{sub.pk}/",
                badge="neutral" if seen_only else "warn",
                badge_text="برای اطلاع" if seen_only else "منتظر تأیید",
                when=step.created_at,
            )
        )
    return items


def _colleagues(person: Person) -> list[Item]:
    from work.colleagues import pending_for

    return [
        Item(
            title="درخواست همکار",
            subtitle=f"{r.person.full_name} ← {r.colleague.full_name}",
            url="/colleagues/approvals/",
            badge="warn",
            badge_text="منتظر تأیید",
            when=r.created_at,
        )
        for r in pending_for(person)
    ]


def _collab(person: Person) -> list[Item]:
    from work.collab import pending_for

    return [
        Item(
            title=f"عضویت در کار مشترک «{r.project.title}»",
            subtitle=r.person.full_name,
            url="/collab/approvals/",
            badge="warn",
            badge_text="منتظر تأیید",
            when=r.created_at,
        )
        for r in pending_for(person)
    ]


def _handovers(person: Person) -> list[Item]:
    from shift.handover import unread_receipts

    return [
        Item(
            title="تحویل شیفت",
            subtitle=getattr(r.handover.from_person, "full_name", "") or "",
            url="/handover/received/",
            badge="warn",
            badge_text="خواندن لازم است",
            when=r.due_at,
        )
        for r in unread_receipts(person)
    ]


def _duties(person: Person) -> list[Item]:
    from work.duties import acked_versions, my_duties

    duties = my_duties(person)
    acked = acked_versions(person, duties)
    return [
        Item(
            title=d.title,
            subtitle="وظیفه دائمی تازه یا تغییرکرده",
            url="/duties/",
            badge="warn",
            badge_text="«دریافت شد» لازم است",
        )
        for d in duties
        if (d.pk, d.version) not in acked
    ]


def _finished_requests(person: Person) -> list[Item]:
    from work.models import Request, RequestStatus

    rows = Request.objects.filter(requester=person, status=RequestStatus.DONE).select_related("type")
    return [
        Item(
            title=r.type.name + (f" — {r.place_text}" if r.place_text else ""),
            subtitle="انجام شد؛ لطفاً تأیید کنید",
            url=f"/requests/{r.pk}/",
            badge="progress",
            badge_text="تأیید انجام",
            when=r.updated_at,
        )
        for r in rows
    ]


SOURCES = (_forms, _colleagues, _collab, _handovers, _duties, _finished_requests)


def waiting_for(person: Person) -> list[Item]:
    items: list[Item] = []
    for source in SOURCES:
        items.extend(source(person))
    return items
