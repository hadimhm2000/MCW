"""Personal to-do list: each person's private notes of their own tasks.

Every query runs as the owner (rls_context), so PostgreSQL itself hides other people's rows; there
is no system or admin path. Items are never hard-deleted and their text is never logged.
"""

from __future__ import annotations

import uuid

from django.db import IntegrityError
from django.utils import timezone

from core.activity import log_event
from core.models import RecordStatus
from core.offline import OpResult, Rejected
from core.rls import rls_context
from identity.models import Person
from work.models import PersonalTodo

MAX_TEXT = 500
EMPTY = "متن کار را بنویسید."
NOT_FOUND = "این مورد پیدا نشد."


class TodoError(ValueError):
    """Message is safe to show (Persian)."""


def _clean(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise TodoError(EMPTY)
    if len(text) > MAX_TEXT:
        raise TodoError(f"متن حداکثر {MAX_TEXT} نویسه است.")
    return text


def mine(person: Person) -> tuple[list[PersonalTodo], list[PersonalTodo]]:
    """(open items, newest first; done items, latest done first)."""
    with rls_context(person.pk):
        rows = list(
            PersonalTodo.objects.filter(owner=person, deleted_at__isnull=True).order_by("-created_at")
        )
    open_items = [r for r in rows if r.done_at is None]
    done = sorted(
        (r for r in rows if r.done_at is not None), key=lambda r: r.done_at or r.created_at, reverse=True
    )
    return open_items, done


def add(person: Person, text: str, client_uuid: uuid.UUID | None = None) -> PersonalTodo:
    """Idempotent on client_uuid (offline queue, double submit)."""
    clean = _clean(text)
    key = client_uuid or uuid.uuid4()
    try:
        with rls_context(person.pk):
            item, created = PersonalTodo.objects.get_or_create(
                client_uuid=key, defaults={"owner": person, "text": clean}
            )
            if item.owner_id != person.pk:
                raise TodoError(NOT_FOUND)
            if created:
                log_event("todo.added", actor=person, obj=item)
    except IntegrityError:  # the uuid belongs to someone else's (invisible) row
        raise TodoError(NOT_FOUND) from None
    return item


def _get(person: Person, item_id: int) -> PersonalTodo:
    item = (
        PersonalTodo.objects.select_for_update()
        .filter(pk=item_id, owner=person, deleted_at__isnull=True)
        .first()
    )
    if item is None:
        raise TodoError(NOT_FOUND)
    return item


def toggle(person: Person, item_id: int) -> PersonalTodo:
    with rls_context(person.pk):
        item = _get(person, item_id)
        item.done_at = None if item.done_at else timezone.now()
        item.save(update_fields=["done_at", "updated_at"])
        log_event("todo.done" if item.done_at else "todo.reopened", actor=person, obj=item)
    return item


def remove(person: Person, item_id: int) -> None:
    with rls_context(person.pk):
        item = _get(person, item_id)
        item.status = RecordStatus.INACTIVE
        item.deleted_at = timezone.now()
        item.save(update_fields=["status", "deleted_at", "updated_at"])
        log_event("todo.removed", actor=person, obj=item)


def offline_add(person: Person, payload: dict[str, str], client_uuid: uuid.UUID) -> OpResult:
    try:
        item = add(person, str(payload.get("text", "")), client_uuid)
    except TodoError as exc:
        raise Rejected(str(exc)) from exc
    return OpResult("applied", "ثبت شد.", {"id": item.pk})
