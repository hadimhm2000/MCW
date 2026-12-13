"""«خلاصه کار من»: personal numbers come from the person's own tasks and requests only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.utils import timezone

from work import flow, stats
from work.models import Task

pytestmark = pytest.mark.django_db


def _done_task(world, *, late: bool):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], place="خط ۲"))
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world["repairer"], "repairer")])
    flow.mark_seen(world["repairer"], task)
    flow.mark_done(world["repairer"], task)
    due = timezone.now() + (timedelta(hours=-1) if late else timedelta(hours=5))
    Task.objects.filter(pk=task.pk).update(due_at=due)
    return task


def test_month_bounds_follow_the_jalali_calendar():
    start, nxt, prev, name = stats.month_bounds(date(2026, 12, 13))  # 22 Azar 1405
    assert (start, nxt, prev, name) == (date(2026, 11, 22), date(2026, 12, 22), date(2026, 10, 23), "آذر")
    assert stats.month_bounds(date(2027, 3, 25))[2] == date(2027, 2, 20)  # Farvardin -> Esfand before it
    assert stats.week_start(date(2026, 12, 13)) == date(2026, 12, 12)  # Sunday -> Saturday


def test_counts_on_time_and_week(world):
    _done_task(world, late=False)
    _done_task(world, late=True)
    s = stats.for_person(world["repairer"])
    assert s.done_month == 2 and s.done_week == 2
    assert (s.on_time.on_time, s.on_time.late, s.on_time.percent) == (1, 1, 50)
    assert sum(p.done for p in s.week) == 2 and sum(p.is_today for p in s.week) == 1
    asked = stats.for_person(world["worker"])
    assert asked.done_month == 0 and sum(p.asked for p in asked.week) == 2
    paths = stats.chart_paths(s.week)
    assert len(paths["done"].split()) == 7


def test_page_renders_for_the_owner(world, login_as):
    _done_task(world, late=False)
    body = login_as(world["repairer"]).get("/dashboard/summary/").content.decode()
    assert "خلاصه کار من" in body and "روند این هفته" in body and "۱۰۰٪" in body
    assert login_as(world["worker"]).get("/dashboard/summary/").status_code == 200
