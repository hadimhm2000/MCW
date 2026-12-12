"""Shift windows: when a shift starts and ends on a given day, and whether a person is on shift now.

Shifts that cross midnight end on the next day. Step 2.9 adds the unit view (active and next shift).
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


def window_at(shift: Shift, now: datetime) -> tuple[datetime, datetime] | None:
    """The window of `shift` that contains `now`, if any (checks today's and yesterday's start)."""
    local = timezone.localtime(now).date()
    for day in (local, local - timedelta(days=1)):
        window = shift_window(shift, day)
        if window and window[0] <= now < window[1]:
            return window
    return None


def is_on_shift(person: object, now: datetime | None = None) -> bool:
    """True when the person's shift covers `now`. Unknown shift (none set, no times) counts as on shift,
    so nobody misses notifications because their shift was not entered."""
    shift = getattr(person, "shift", None)
    if shift is None or shift.start_time is None or shift.end_time is None:
        return True
    return window_at(shift, now or timezone.now()) is not None
