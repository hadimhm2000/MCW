"""«داشبورد من» (section 6.2): what the person has to do today, what is late, what to follow up.

All querysets run inside the request's RLS context, so the counts only include rows the person may see.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from core import feeds
from identity.models import Person
from org.models import DutyFrequency, PositionDuty
from work import flow
from work.models import (
    OPEN_TASK_STATUSES,
    Colleague,
    ColleagueStatus,
    Request,
    RequestStatus,
    Task,
)

OPEN_REQUEST = (
    RequestStatus.SUBMITTED,
    RequestStatus.APPROVED,
    RequestStatus.ASSIGNED,
    RequestStatus.SEEN,
    RequestStatus.IN_PROGRESS,
    RequestStatus.RETURNED,
    RequestStatus.DONE,
)
DAILY_DUTIES = (DutyFrequency.DAILY, DutyFrequency.SHIFT_START, DutyFrequency.SHIFT_END)


def _is_late(task: Task, now: datetime) -> bool:
    return task.is_delayed or (task.due_at is not None and task.due_at < now)


def duties_today(person: Person) -> list[PositionDuty]:
    """Permanent duties of the person's current posts that repeat every day or shift."""
    from work.routing import _open_rows

    position_ids = list(person.assignments.filter(_open_rows()).values_list("position_id", flat=True))
    return list(
        PositionDuty.objects.filter(position_id__in=position_ids, frequency__in=DAILY_DUTIES)
        .filter(Q(person__isnull=True) | Q(person=person))
        .order_by("frequency", "title")
    )


def follow_ups(person: Person) -> tuple[list[Task], list[Request]]:
    """Work I gave out or asked for that is not closed yet."""
    tasks = list(
        Task.objects.filter(assigned_by=person, status__in=OPEN_TASK_STATUSES)
        .exclude(assigned_to=person)
        .select_related("assigned_to", "request")
        .order_by("due_at")
    )
    requests = list(
        Request.objects.filter(requester=person, status__in=OPEN_REQUEST)
        .select_related("type")
        .order_by("-created_at")
    )
    return tasks, requests


def colleagues(person: Person) -> list[Person]:
    rows = Colleague.objects.filter(status=ColleagueStatus.APPROVED).filter(
        Q(person=person) | Q(colleague=person)
    )
    ids = {r.colleague_id if r.person_id == person.pk else r.person_id for r in rows}
    return list(Person.objects.filter(pk__in=ids, status="active").order_by("first_name"))


@dataclass
class Dashboard:
    today: list[Task] = field(default_factory=list)
    late: list[Task] = field(default_factory=list)
    duties: list[PositionDuty] = field(default_factory=list)
    follow_tasks: list[Task] = field(default_factory=list)
    follow_requests: list[Request] = field(default_factory=list)
    approvals: list[Request] = field(default_factory=list)
    returned: list[Task] = field(default_factory=list)
    colleagues: list[Person] = field(default_factory=list)
    feeds: dict[str, feeds.Feed] = field(default_factory=dict)
    is_supervisor: bool = False

    @property
    def counts(self) -> dict[str, int]:
        return {
            "today": len(self.today) + len(self.duties),
            "late": len(self.late),
            "follow": len(self.follow_tasks) + len(self.follow_requests),
            "approvals": len(self.approvals) + len(self.returned),
        }


def build(person: Person, now: datetime | None = None) -> Dashboard:
    from org.access import can

    now = now or timezone.now()
    from work.views import my_open_tasks

    tasks = my_open_tasks(person)  # already sorted by priority, then due time
    late = [t for t in tasks if _is_late(t, now)]
    today = [t for t in tasks if not _is_late(t, now)]  # assigned to me, plus due today
    follow_tasks, follow_requests = follow_ups(person)
    return Dashboard(
        today=today,
        late=late,
        duties=duties_today(person),
        follow_tasks=follow_tasks,
        follow_requests=follow_requests,
        approvals=flow.pending_approvals(person),
        returned=flow.returned_tasks(person),
        colleagues=colleagues(person),
        feeds={name: feeds.get(name, person) for name in feeds.FEEDS},
        is_supervisor=can(person, "request.approve"),
    )
