"""Template context shared by every page."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils import timezone

from core.templatetags.fa import format_jdate, jweekday


def karghahyar(request: HttpRequest) -> dict[str, Any]:
    now = timezone.now()
    return {"kh": {"today": f"{jweekday(now)} {format_jdate(now)}"}}
