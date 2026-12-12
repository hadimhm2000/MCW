"""Profile cards and Persian-aware people search (section 4.3).

Both read the directory views (every colleague may see the profile card); the phone is
already masked there according to `phone_visibility`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db import connection

from core.rls import system_context
from core.text import search_key
from org.models import Position, Shift

_COLUMNS = (
    "id, employee_code, first_name, last_name, photo_file_id, shift_id, status, phone, phone_visibility"
)


@dataclass
class Card:
    id: int
    employee_code: str
    first_name: str
    last_name: str
    photo_file_id: int | None
    shift_id: int | None
    status: str
    phone: str
    phone_visibility: str
    posts: list[dict[str, Any]] = field(default_factory=list)
    shift_name: str = ""
    superior: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def initials(self) -> str:
        return "".join(part[:1] for part in (self.first_name, self.last_name) if part)


def _cards(where: str, params: list[Any], limit: int = 50) -> list[Card]:
    with connection.cursor() as cur:
        cur.execute(
            f"SELECT {_COLUMNS} FROM person_directory WHERE {where} "  # noqa: S608 (fixed SQL, values bound)
            "ORDER BY last_name, first_name, id LIMIT %s",
            [*params, limit],
        )
        return [Card(*row) for row in cur.fetchall()]


def _posts_of(person_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not person_ids:
        return {}
    with connection.cursor() as cur:
        cur.execute(
            "SELECT person_id, position_id, is_primary FROM position_directory WHERE person_id = ANY(%s)",
            [person_ids],
        )
        rows = cur.fetchall()
    positions = {p.pk: p for p in Position.objects.filter(pk__in={r[1] for r in rows}).select_related("unit")}
    result: dict[int, list[dict[str, Any]]] = {}
    for person_id, position_id, is_primary in rows:
        p = positions.get(position_id)
        if p is not None:
            result.setdefault(person_id, []).append(
                {"id": p.pk, "title": p.title, "unit": p.unit.name, "is_primary": is_primary}
            )
    for posts in result.values():
        posts.sort(key=lambda x: (not x["is_primary"], x["title"]))
    return result


def search_people(query: str, limit: int = 50) -> list[Card]:
    """Match name, surname, personnel code, post title or unit name (ی/ي, ک/ك, half-space, diacritics)."""
    key = search_key(query)
    if not key:
        return []
    matching_posts = [
        p.pk
        for p in Position.objects.filter(status="active").select_related("unit")
        if key in search_key(p.title) or key in search_key(p.unit.name)
    ]
    holder_ids: list[int] = []
    if matching_posts:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT person_id FROM position_directory WHERE position_id = ANY(%s)", [matching_posts]
            )
            holder_ids = [r[0] for r in cur.fetchall()]
    like = "%" + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    cards = _cards(
        "status = 'active' AND (replace(search_text, ' ', '') LIKE %s OR id = ANY(%s))",
        [like, holder_ids],
        limit,
    )
    posts = _posts_of([c.id for c in cards])
    for c in cards:
        c.posts = posts.get(c.id, [])
    return cards


def profile_card(person_id: int) -> Card | None:
    cards = _cards("id = %s", [person_id], 1)
    if not cards:
        return None
    card = cards[0]
    card.posts = _posts_of([card.id]).get(card.id, [])
    if card.shift_id:
        card.shift_name = Shift.objects.filter(pk=card.shift_id).values_list("name", flat=True).first() or ""
    # The upstream's name is directory data; reading the chain needs the whole tree.
    from identity.bulk import superior_of
    from identity.models import Person

    with system_context():
        person = Person.objects.filter(pk=card.id).first()
        boss = superior_of(person) if person else None
        card.superior = boss.full_name if boss else ""
    return card
