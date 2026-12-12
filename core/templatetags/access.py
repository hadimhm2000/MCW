"""Template filter: {% if request.person|can:"org.edit" %}."""

from typing import Any

from django import template

from org.access import can as can_check

register = template.Library()


@register.filter(name="can")
def can_filter(person: Any, permission: str) -> bool:
    return can_check(person, permission)
