"""Python mirror of the RLS visibility rule (the database enforces the same rule)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import connection

if TYPE_CHECKING:
    from identity.models import Person


def can_see_person(viewer: Person, target: Person) -> bool:
    """Ask PostgreSQL (`kh_can_see_person`) so Python and RLS never disagree."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT kh_can_see_person(%s, %s)", [viewer.pk, target.pk])
        row = cursor.fetchone()
    return bool(row and row[0])
