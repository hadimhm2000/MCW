"""Template context shared by every page."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils import timezone

from core.templatetags.fa import format_jdate, jweekday


def karghahyar(request: HttpRequest) -> dict[str, Any]:
    now = timezone.now()
    kh: dict[str, Any] = {"today": f"{jweekday(now)} {format_jdate(now)}", "today_date": format_jdate(now)}
    from identity.pins import min_length

    kh["password_min"] = min_length()
    session = getattr(request, "login_session", None)
    if session is not None and session.is_kiosk:
        from core.config import get_int

        kh["kiosk_idle"] = get_int("kiosk.idle_seconds")
    return {"kh": kh}
