"""Load the people linked to rows the viewer may already see.

Row-level security on `persons` hides people outside the viewer's scope. A worker
(scope "self") cannot see the head who referred a task to them, so a
`select_related("assigned_by")` turns into an INNER JOIN that silently drops the
task itself. Views therefore fetch such rows without the person join, check the
row's own visibility, and then fill the person fields here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from core.rls import system_context
from identity.models import Person


def attach_people[T](rows: Iterable[T], *fields: str) -> list[T]:
    """Set each `field` (a Person foreign key) on every row, read in the system context.

    Only call this for rows the viewer is allowed to see: it shows the names of the
    people directly linked to them (requester, assignee, referrer ...).
    """
    items = list(rows)
    ids = {getattr(row, f"{name}_id") for row in items for name in fields} - {None}
    if not ids:
        return items
    with system_context():
        people = Person.objects.in_bulk(ids)
    for row in items:
        for name in fields:
            pid = getattr(row, f"{name}_id")
            if pid in people:
                setattr(row, name, people[pid])
    return items


def post_titles(people: Sequence[Person]) -> dict[int, str]:
    """Primary post title of each person (or the full name when they hold none)."""
    from work.routing import primary_position

    out: dict[int, str] = {}
    with system_context():
        for person in people:
            if person.pk not in out:
                post = primary_position(person)
                out[person.pk] = post.title if post else person.full_name
    return out


def active_people(ids: Iterable[int]) -> dict[int, Person]:
    """Active people by id, read in the system context (a referral target may be out of scope)."""
    with system_context():
        return {p.pk: p for p in Person.objects.filter(pk__in=list(ids), status="active")}
