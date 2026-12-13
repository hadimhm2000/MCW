"""Personal work summary («خلاصه کار من»): counts of the viewer's own tasks and requests.

Only rows the person may already read are counted (their own tasks and requests),
and every count runs under the request's RLS context. Months are Jalali months
and the week starts on Saturday, as on the factory calendar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import jdatetime
from django.utils import timezone

from identity.models import Person
from work.models import Request, Task, TaskStatus

DONE = (TaskStatus.DONE, TaskStatus.CLOSED)
WEEKDAYS = ("ش", "ی", "د", "س", "چ", "پ", "ج")  # Saturday first


@dataclass
class Point:
    label: str
    done: int
    asked: int
    is_today: bool


@dataclass
class OnTime:
    on_time: int = 0
    late: int = 0
    near_due: int = 0
    percent: int | None = None
    change: int | None = None  # percentage points against the month before


@dataclass
class Stats:
    month_name: str
    done_month: int
    declined_month: int
    assigned: int
    in_progress: int
    done_week: int
    week: list[Point] = field(default_factory=list)
    week_total: int = 0
    on_time: OnTime = field(default_factory=OnTime)


def _start(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, datetime.min.time()))


def month_bounds(today: date) -> tuple[date, date, date, str]:
    """(this month start, next month start, previous month start, month name) in the Jalali calendar."""
    j = jdatetime.date.fromgregorian(date=today)
    first = jdatetime.date(j.year, j.month, 1)
    nxt = jdatetime.date(j.year + (j.month == 12), j.month % 12 + 1, 1)
    prev = jdatetime.date(j.year - (j.month == 1), (j.month - 2) % 12 + 1, 1)
    return first.togregorian(), nxt.togregorian(), prev.togregorian(), first.j_months_fa[j.month - 1]


def week_start(today: date) -> date:
    return today - timedelta(days=(today.weekday() + 2) % 7)  # Monday=0 ... Saturday=5


def _on_time(tasks: list[Task]) -> tuple[int, int]:
    on = sum(1 for t in tasks if t.due_at and t.done_at and t.done_at <= t.due_at)
    late = sum(1 for t in tasks if t.due_at and t.done_at and t.done_at > t.due_at)
    return on, late


def _percent(on: int, late: int) -> int | None:
    return round(100 * on / (on + late)) if on + late else None


def for_person(person: Person, now: datetime | None = None) -> Stats:
    now = now or timezone.now()
    today = timezone.localdate(now)
    m_start, m_next, m_prev, month_name = month_bounds(today)
    mine = Task.objects.filter(assigned_to=person)
    done_month = list(
        mine.filter(status__in=DONE, done_at__gte=_start(m_start), done_at__lt=_start(m_next)).only(
            "due_at", "done_at"
        )
    )
    done_prev = list(
        mine.filter(status__in=DONE, done_at__gte=_start(m_prev), done_at__lt=_start(m_start)).only(
            "due_at", "done_at"
        )
    )
    on, late = _on_time(done_month)
    prev_pct = _percent(*_on_time(done_prev))
    pct = _percent(on, late)
    near = (
        mine.exclude(status__in=(*DONE, TaskStatus.DECLINED))
        .filter(due_at__gte=now, due_at__lt=now + timedelta(hours=24))
        .count()
    )
    w0 = week_start(today)
    week: list[Point] = []
    done_times = list(
        mine.filter(
            status__in=DONE, done_at__gte=_start(w0), done_at__lt=_start(w0 + timedelta(days=7))
        ).values_list("done_at", flat=True)
    )
    asked_times = list(
        Request.objects.filter(
            requester=person, created_at__gte=_start(w0), created_at__lt=_start(w0 + timedelta(days=7))
        ).values_list("created_at", flat=True)
    )
    for i, label in enumerate(WEEKDAYS):
        day = w0 + timedelta(days=i)
        week.append(
            Point(
                label=label,
                done=sum(1 for t in done_times if t and timezone.localdate(t) == day),
                asked=sum(1 for t in asked_times if timezone.localdate(t) == day),
                is_today=day == today,
            )
        )
    return Stats(
        month_name=month_name,
        done_month=len(done_month),
        declined_month=mine.filter(declined_at__gte=_start(m_start), declined_at__lt=_start(m_next)).count(),
        assigned=mine.filter(status=TaskStatus.ASSIGNED).count(),
        in_progress=mine.filter(status__in=(TaskStatus.SEEN, TaskStatus.IN_PROGRESS)).count(),
        done_week=len(done_times),
        week=week,
        week_total=len(done_times) + len(asked_times),
        on_time=OnTime(
            on_time=on,
            late=late,
            near_due=near,
            percent=pct,
            change=(pct - prev_pct) if pct is not None and prev_pct is not None else None,
        ),
    )


def chart_paths(week: list[Point], width: int = 480, height: int = 160, pad: int = 12) -> dict[str, str]:
    """SVG polyline points for the two weekly lines (RTL: Saturday on the right)."""
    top = max([1, *(p.done for p in week), *(p.asked for p in week)])
    step = (width - 2 * pad) / (len(week) - 1)

    def pts(values: list[int]) -> str:
        return " ".join(
            f"{width - pad - i * step:.1f},{height - pad - (v / top) * (height - 2 * pad):.1f}"
            for i, v in enumerate(values)
        )

    return {"done": pts([p.done for p in week]), "asked": pts([p.asked for p in week])}


__all__ = ["Stats", "chart_paths", "for_person", "month_bounds", "week_start"]
