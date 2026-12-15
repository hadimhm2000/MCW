"""Template filter: {% if request.person|can:"org.edit" %}."""

from typing import Any

from django import template

from org.access import can as can_check

register = template.Library()


@register.filter(name="can")
def can_filter(person: Any, permission: str) -> bool:
    return can_check(person, permission)


@register.simple_tag(takes_context=True)
def section_tabs(context: Any, key: str) -> str:
    """Tabs of a merged home button (core.menu.SECTIONS); nothing when only one page is allowed."""
    from django.utils.html import format_html, format_html_join
    from django.utils.safestring import mark_safe

    from core.menu import section_tabs as tabs_for

    request = context.get("request")
    person = getattr(request, "person", None)
    if person is None:
        return ""
    tabs = tabs_for(person, key)
    if len(tabs) < 2:
        return ""
    path = request.path
    items = format_html_join(
        "",
        '<a href="{}"{}>{}</a>',
        ((href, mark_safe(' aria-current="page"') if path == href else "", label) for href, label in tabs),
    )
    return format_html('<nav class="kh-tabs kh-tabs--section" aria-label="بخش">{}</nav>', items)
