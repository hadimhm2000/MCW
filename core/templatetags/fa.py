"""Persian/Jalali template helpers: {{ value|fa_digits }}, {{ dt|jdate }}, {% icon "check" %}."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import jdatetime
from django import template
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

from core.icons import ICONS

register = template.Library()

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
WEEKDAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه")


def to_fa_digits(value: Any) -> str:
    return str(value).translate(_FA_DIGITS)


def to_jalali(value: date | datetime) -> jdatetime.date | jdatetime.datetime:
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return jdatetime.datetime.fromgregorian(datetime=value)
    return jdatetime.date.fromgregorian(date=value)


def format_jdate(value: date | datetime | None) -> str:
    """'۲۱ آذر ۱۴۰۵'"""
    if value is None:
        return ""
    j = to_jalali(value)
    return to_fa_digits(f"{j.day} {MONTHS[j.month - 1]} {j.year}")


def format_jtime(value: datetime | None) -> str:
    """'۱۸:۲۶' in the factory time zone."""
    if value is None:
        return ""
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return to_fa_digits(f"{value.hour:02d}:{value.minute:02d}")


def format_jdatetime(value: datetime | None) -> str:
    """'۱۹ آذر ۱۴۰۵، ساعت ۱۸:۲۶'"""
    if value is None:
        return ""
    return f"{format_jdate(value)}، ساعت {format_jtime(value)}"


@register.filter
def fa_digits(value: Any) -> str:
    return to_fa_digits("" if value is None else value)


@register.filter
def get_item(mapping: Any, key: Any) -> Any:
    """`{{ dict|get_item:key }}` for dict lookups with a variable key."""
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def num(value: Any) -> str:
    """A number in Persian digits without a useless '.0' (24.0 -> ۲۴, 0.5 -> ۰٫۵)."""
    if value is None or value == "":
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return to_fa_digits(str(value).replace(".", "٫"))


@register.filter
def jwhen(value: datetime | None) -> str:
    """'امروز ۱۶:۰۰' / 'دیروز ۱۸:۰۰' / 'فردا ۰۸:۰۰', otherwise the Jalali date and time."""
    if value is None:
        return ""
    local = timezone.localtime(value)
    days = (local.date() - timezone.localdate()).days
    names = {0: "امروز", -1: "دیروز", 1: "فردا"}
    if days in names:
        return f"{names[days]} {format_jtime(value)}"
    return format_jdatetime(value)


@register.filter
def overdue(value: datetime | None) -> str:
    """'۲ ساعت تأخیر' / '۴۰ دقیقه تأخیر' / '۳ روز تأخیر' for a past due time (empty if not late)."""
    if value is None:
        return ""
    minutes = int((timezone.now() - value).total_seconds() // 60)
    if minutes <= 0:
        return ""
    if minutes < 60:
        return f"{to_fa_digits(minutes)} دقیقه تأخیر"
    if minutes < 48 * 60:
        return f"{to_fa_digits(minutes // 60)} ساعت تأخیر"
    return f"{to_fa_digits(minutes // 1440)} روز تأخیر"


@register.filter
def ago(value: datetime | None) -> str:
    """'۱۵ دقیقه پیش' / '۱ ساعت پیش' / Jalali date for older times."""
    if value is None:
        return ""
    minutes = int((timezone.now() - value).total_seconds() // 60)
    if minutes < 1:
        return "همین الان"
    if minutes < 60:
        return f"{to_fa_digits(minutes)} دقیقه پیش"
    if minutes < 24 * 60:
        return f"{to_fa_digits(minutes // 60)} ساعت پیش"
    return format_jdatetime(value)


def format_duration(value: timedelta | None) -> str:
    """'۴۵ دقیقه' / '۳ ساعت ۱۰ دقیقه' / '۲ روز ۵ ساعت' (empty for None)."""
    if value is None:
        return ""
    minutes = max(0, int(value.total_seconds() // 60))
    if minutes < 60:
        return f"{to_fa_digits(minutes)} دقیقه"
    hours, mins = divmod(minutes, 60)
    if hours < 48:
        return f"{to_fa_digits(hours)} ساعت" + (f" {to_fa_digits(mins)} دقیقه" if mins else "")
    days, hrs = divmod(hours, 24)
    return f"{to_fa_digits(days)} روز" + (f" {to_fa_digits(hrs)} ساعت" if hrs else "")


@register.filter
def duration(value: timedelta | None) -> str:
    return format_duration(value)


@register.filter
def jdate(value: date | datetime | None) -> str:
    return format_jdate(value)


@register.filter
def jdate_input(value: date | datetime | None) -> str:
    """'۱۴۰۵/۰۹/۲۴': the value of a date field, which the date picker and the server can read."""
    if value is None:
        return ""
    j = to_jalali(value)
    return to_fa_digits(f"{j.year:04d}/{j.month:02d}/{j.day:02d}")


@register.filter
def jtime(value: datetime | None) -> str:
    return format_jtime(value)


@register.filter(name="jdatetime")
def jdatetime_filter(value: datetime | None) -> str:
    return format_jdatetime(value)


@register.filter
def jweekday(value: date | datetime | None) -> str:
    if value is None:
        return ""
    return WEEKDAYS[to_jalali(value).weekday()]




@register.simple_tag
def icon(name: str, size: int = 20, label: str = "") -> SafeString:
    body = ICONS.get(name, ICONS["dot"])
    aria = format_html('role="img" aria-label="{}"', label) if label else mark_safe('aria-hidden="true"')
    return format_html(
        '<svg class="kh-ico" width="{}" height="{}" viewBox="0 0 24 24" fill="currentColor" {} focusable="false">{}</svg>',
        size,
        size,
        aria,
        mark_safe(body),  # noqa: S308  (static, trusted SVG paths)
    )


STATUS = {
    "ok": ("check", "انجام شد"),
    "warn": ("alert", "در انتظار"),
    "urgent": ("x", "فوری"),
    "progress": ("dot", "در حال انجام"),
    "neutral": ("dot", ""),
}


@register.inclusion_tag("components/status_badge.html")
def status_badge(kind: str, text: str = "") -> dict[str, Any]:
    icon_name, default_text = STATUS.get(kind, STATUS["neutral"])
    return {
        "kind": kind if kind in STATUS else "neutral",
        "icon_name": icon_name,
        "text": text or default_text,
    }
