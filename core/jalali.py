"""Parse dates typed by users: Jalali (1405/01/15) or ISO (2026-04-04), Persian digits allowed."""

from __future__ import annotations

import re
from datetime import date

import jdatetime

from core.text import normalize_fa

_PATTERN = re.compile(
    r"^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$|^(\d{4})(\d{2})(\d{2})$"
)  # 1405/09/16 or 14050916


def parse_user_date(value: str) -> date:
    text = normalize_fa(str(value or "")).replace(" ", "")
    match = _PATTERN.match(text)
    if not match:
        raise ValueError("تاریخ را به شکل ۱۴۰۵/۰۱/۱۵ وارد کنید.")
    y, m, d = (int(x) for x in match.groups() if x is not None)
    try:
        if y < 1700:
            return jdatetime.date(y, m, d).togregorian()  # type: ignore[no-any-return]
        return date(y, m, d)
    except ValueError:
        raise ValueError("تاریخ نامعتبر است.") from None
