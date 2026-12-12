"""Shift windows: when a shift starts and ends on a given day, and whether a person is on shift now.

Shifts that cross midnight end on the next day (the shift date is the day it starts). A shift with
`works_on_holidays = False` does not run on the official holidays of the factory calendar.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.utils import timezone

from org.models import Shift


def shift_window(shift: Shift, day: date) -> tuple[datetime, datetime] | None:
    """Aware start and end of `shift` when it starts on local date `day` (None if the times are not set)."""
    if shift.start_time is None or shift.end_time is None:
        return None
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, shift.start_time), tz)
    end_day = day + timedelta(days=1) if shift.crosses_midnight or shift.end_time <= shift.start_time else day
    end = timezone.make_aware(datetime.combine(end_day, shift.end_time), tz)
    return start, end


def is_day_off(shift: Shift, day: date) -> bool:
    from core.models import Holiday

    return not shift.works_on_holidays and Holiday.objects.filter(date=day).exists()


def window_at(shift: Shift, now: datetime) -> tuple[datetime, datetime] | None:
    """The window of `shift` that contains `now`, if any (checks today's and yesterday's start)."""
    found = occurrence_at(shift, now)
    return (found[1], found[2]) if found else None


def occurrence_at(shift: Shift, now: datetime) -> tuple[date, datetime, datetime] | None:
    """(shift date, start, end) of the occurrence running at `now`."""
    local = timezone.localtime(now).date()
    for day in (local, local - timedelta(days=1)):
        window = shift_window(shift, day)
        if window and window[0] <= now < window[1] and not is_day_off(shift, day):
            return day, window[0], window[1]
    return None


def next_occurrence(shift: Shift, after: datetime, days: int = 14) -> tuple[date, datetime, datetime] | None:
    """The first occurrence that starts at or after `after` (skipping days off)."""
    local = timezone.localtime(after).date()
    for offset in range(-1, days):
        day = local + timedelta(days=offset)
        window = shift_window(shift, day)
        if window and window[0] >= after and not is_day_off(shift, day):
            return day, window[0], window[1]
    return None


def unit_shifts(
    unit_id: int, now: datetime | None = None
) -> tuple[list[Shift], list[tuple[Shift, datetime]]]:
    """Active shifts of a unit now, and the next shift(s) to start (by people of its shift posts)."""
    from org.models import PersonPosition

    now = now or timezone.now()
    shift_ids = set(
        PersonPosition.objects.filter(
            position__unit_id=unit_id,
            position__is_shift_position=True,
            position__status="active",
            person__status="active",
            person__shift__isnull=False,
            ends_on__isnull=True,
        ).values_list("person__shift_id", flat=True)
    )
    shifts = list(Shift.objects.filter(pk__in=shift_ids, status="active"))
    active = [s for s in shifts if occurrence_at(s, now)]
    upcoming: list[tuple[Shift, datetime]] = []
    for s in shifts:
        nxt = next_occurrence(s, now)
        if nxt:
            upcoming.append((s, nxt[1]))
    upcoming.sort(key=lambda x: x[1])
    first = [u for u in upcoming if u[1] == upcoming[0][1]] if upcoming else []
    return active, first


def is_on_shift(person: object, now: datetime | None = None) -> bool:
    """True when the person's shift covers `now`. Unknown shift (none set, no times) counts as on shift,
    so nobody misses notifications because their shift was not entered."""
    shift = getattr(person, "shift", None)
    if shift is None or shift.start_time is None or shift.end_time is None:
        return True
    return window_at(shift, now or timezone.now()) is not None
