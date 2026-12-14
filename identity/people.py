"""Profile cards and Persian-aware people search (section 4.3).

Both read the directory views (every colleague may see the profile card); the phone is
already masked there according to `phone_visibility`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db import connection

from core.rls import system_context
from core.text import normalize_fa, search_key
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
    rank: int = 0  # search_people: 0 exact ... 5 near match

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


# Letters that differ only by their dots: a slip of the finger often swaps them (ع/غ, س/ش...).
_SKELETON = str.maketrans(
    {
        **dict.fromkeys("پتث", "ب"),
        **dict.fromkeys("چخج", "ح"),
        "ذ": "د",
        **dict.fromkeys("زژ", "ر"),
        "ش": "س",
        "ض": "ص",
        "ظ": "ط",
        "غ": "ع",
        "ق": "ف",
        "گ": "ک",
    }
)


def _skeleton(text: str) -> str:
    return text.translate(_SKELETON)


def _rank(key: str, card: Card, post_keys: list[str]) -> int | None:
    """0 = exact, 1 = starts the name/code, 2 = starts a word, 3 = inside the name, 4 = post or unit,
    5 = the same letters up to their dots (a near match). None = no match."""
    first, last = search_key(card.first_name), search_key(card.last_name)
    code, full = search_key(card.employee_code), first + last
    if key in (full, code, first, last):
        return 0
    if full.startswith(key) or code.startswith(key) or last.startswith(key):
        return 1
    words = normalize_fa(f"{card.first_name} {card.last_name}").split()
    if any(search_key(w).startswith(key) for w in words):
        return 2
    if key in full or key in code:
        return 3
    if any(key in pk for pk in post_keys):
        return 4
    near = _skeleton(key)
    if near in _skeleton(full) or any(near in _skeleton(pk) for pk in post_keys):
        return 5
    return None


def search_people(query: str, limit: int = 50) -> list[Card]:
    """Match any part of a name, surname, personnel code, post title or unit name (ی/ي, ک/ك,
    half-space, diacritics), best matches first: exact, then starts-with, then contains, then
    names that differ only by the dots of a letter. Each card's `rank` says which."""
    key = search_key(query)
    if not key:
        return []
    cards = _cards("status = 'active'", [], 100_000)
    posts = _posts_of([c.id for c in cards])
    found: list[tuple[int, Card]] = []
    for c in cards:
        c.posts = posts.get(c.id, [])
        post_keys = [search_key(f"{p['title']} {p['unit']}") for p in c.posts]
        post_keys += [search_key(p["title"]) + search_key(p["unit"]) for p in c.posts]
        rank = _rank(key, c, post_keys)
        if rank is not None:
            c.rank = rank
            found.append((rank, c))
    found.sort(key=lambda rc: (rc[0], rc[1].last_name, rc[1].first_name, rc[1].id))
    return [c for _, c in found[:limit]]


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
