"""Bulk assignment of upstream / shift supervisor / shift / unit (section 4.2), with preview and undo.

A BulkOperation is created at preview time (applied_at empty) and holds, per person, the value
before and after. Applying and undoing write activity events. Undo is possible for
`bulk.undo_hours` hours and only restores rows that nobody changed since.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from core.activity import log_event
from core.config import get_int
from identity.models import BulkKind, BulkOperation, Person, PersonStatus
from org.models import PersonPosition, Position, Shift

MAX_CHAIN = 200


class BulkError(ValueError):
    """Message is safe to show (Persian)."""


@dataclass
class Filters:
    unit_id: int | None = None
    shift_id: int | None = None
    position_id: int | None = None
    no_superior: bool = False
    query: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v}


def _today() -> Any:
    return timezone.localdate()


def _open_rows() -> QuerySet[PersonPosition]:
    today = _today()
    return PersonPosition.objects.filter(starts_on__lte=today).filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=today)
    )


def primary_row(person: Person) -> PersonPosition | None:
    rows = _open_rows().filter(person=person).order_by("-is_primary", "id")
    return rows.first()


def filter_people(f: Filters) -> QuerySet[Person]:
    qs = Person.objects.filter(status=PersonStatus.ACTIVE, deleted_at__isnull=True)
    if f.shift_id:
        qs = qs.filter(shift_id=f.shift_id)
    if f.position_id:
        qs = qs.filter(pk__in=_open_rows().filter(position_id=f.position_id).values("person_id"))
    if f.unit_id:
        qs = qs.filter(pk__in=_open_rows().filter(position__unit_id=f.unit_id).values("person_id"))
    if f.no_superior:
        qs = qs.exclude(pk__in=_open_rows().filter(reports_to__isnull=False).values("person_id"))
    if f.query:
        from core.text import normalize_fa

        qs = qs.filter(search_text__contains=normalize_fa(f.query))
    return qs.order_by("last_name", "first_name")


# --- chain helpers -----------------------------------------------------------------------------


def superior_of(person: Person) -> Person | None:
    """Effective direct upstream: the person-level override, else a holder of the parent post."""
    row = primary_row(person)
    if row is None:
        return None
    if row.reports_to_id:
        return row.reports_to
    parent_id = row.position.parent_position_id
    while parent_id:
        holder = (
            _open_rows()
            .filter(position_id=parent_id, person__status=PersonStatus.ACTIVE)
            .order_by("id")
            .first()
        )
        if holder:
            return holder.person
        parent_id = Position.objects.filter(pk=parent_id).values_list("parent_position_id", flat=True).first()
    return None


def would_loop(person: Person, new_superior: Person, overrides: dict[int, int] | None = None) -> bool:
    """True if `new_superior` reports (directly or not) to `person`."""
    overrides = overrides or {}
    node: Person | None = new_superior
    seen: set[int] = set()
    for _ in range(MAX_CHAIN):
        if node is None:
            return False
        if node.pk == person.pk:
            return True
        if node.pk in seen:
            return False
        seen.add(node.pk)
        if node.pk in overrides:
            node = Person.objects.filter(pk=overrides[node.pk]).first()
        else:
            node = superior_of(node)
    return True


# --- preview -----------------------------------------------------------------------------------------


@dataclass
class Item:
    person: Person
    before: Any = None
    after: Any = None
    before_label: str = ""
    after_label: str = ""
    error: str = ""


@dataclass
class Preview:
    kind: str
    items: list[Item] = field(default_factory=list)

    @property
    def ok_items(self) -> list[Item]:
        return [i for i in self.items if not i.error]

    @property
    def errors(self) -> list[Item]:
        return [i for i in self.items if i.error]

    def summary(self) -> list[tuple[str, str, int]]:
        """("from", "to", count) groups, e.g. 42 people from X to Y."""
        groups: dict[tuple[str, str], int] = {}
        for i in self.ok_items:
            groups[(i.before_label, i.after_label)] = groups.get((i.before_label, i.after_label), 0) + 1
        return [(a, b, n) for (a, b), n in sorted(groups.items(), key=lambda g: -g[1])]


def _label_person(p: Person | None) -> str:
    return p.full_name if p else "—"


def plan(kind: str, people: list[Person], target: Any) -> Preview:
    """target: Person for superior/supervisor, Shift for set_shift, Position for move_unit."""
    preview = Preview(kind=kind)
    planned: dict[int, int] = {}
    for person in people:
        item = Item(person=person)
        row = primary_row(person)
        if kind in (BulkKind.SET_SUPERIOR, BulkKind.SET_SHIFT_SUPERVISOR):
            if not isinstance(target, Person) or not target.is_active:
                item.error = "بالادست انتخاب‌شده فعال نیست."
            elif row is None:
                item.error = "این فرد پست ندارد."
            elif target.pk == person.pk:
                item.error = "فرد نمی‌تواند بالادست خودش باشد (حلقه)."
            elif kind == BulkKind.SET_SUPERIOR and would_loop(person, target, planned):
                item.error = "این تغییر حلقه می‌سازد: بالادست جدید زیرمجموعه همین فرد است."
            else:
                current = row.reports_to if kind == BulkKind.SET_SUPERIOR else row.shift_supervisor
                if kind == BulkKind.SET_SUPERIOR and current is None:
                    current = superior_of(person)
                item.before = {
                    "row": row.pk,
                    "value": row.reports_to_id if kind == BulkKind.SET_SUPERIOR else row.shift_supervisor_id,
                }
                item.after = {"row": row.pk, "value": target.pk}
                item.before_label, item.after_label = _label_person(current), target.full_name
                if kind == BulkKind.SET_SUPERIOR:
                    planned[person.pk] = target.pk
        elif kind == BulkKind.SET_SHIFT:
            if not isinstance(target, Shift):
                item.error = "شیفت پیدا نشد."
            else:
                item.before, item.after = {"value": person.shift_id}, {"value": target.pk}
                item.before_label = person.shift.name if person.shift_id and person.shift else "—"
                item.after_label = target.name
        elif kind == BulkKind.MOVE_UNIT:
            if not isinstance(target, Position) or not target.is_active:
                item.error = "پست مقصد فعال نیست."
            elif row is None:
                item.error = "این فرد پست ندارد."
            elif row.position_id == target.pk:
                item.error = "این فرد همین حالا در این پست است."
            else:
                item.before = {"row": row.pk, "value": row.position_id}
                item.after = {"value": target.pk}
                item.before_label = f"{row.position.title} ({row.position.unit.name})"
                item.after_label = f"{target.title} ({target.unit.name})"
        else:
            item.error = "نوع عملیات نامعتبر است."
        if not item.error and item.before == item.after:
            item.error = "تغییری ندارد."
        preview.items.append(item)
    return preview


def plan_from_rows(rows: list[tuple[str, str]]) -> Preview:
    """Excel upload: (person code, upstream code) pairs -> set_superior preview."""
    preview = Preview(kind=BulkKind.SET_SUPERIOR)
    planned: dict[int, int] = {}
    for person_code, superior_code in rows:
        person = Person.objects.filter(employee_code=person_code, status=PersonStatus.ACTIVE).first()
        target = Person.objects.filter(employee_code=superior_code, status=PersonStatus.ACTIVE).first()
        if person is None:
            preview.items.append(
                Item(
                    person=Person(employee_code=person_code, first_name=person_code, last_name=""),
                    error="فرد با این کد پیدا نشد یا فعال نیست.",
                )
            )
            continue
        if target is None:
            preview.items.append(
                Item(person=person, error=f"بالادست با کد {superior_code} پیدا نشد یا فعال نیست.")
            )
            continue
        sub = plan(BulkKind.SET_SUPERIOR, [person], target)
        item = sub.items[0]
        if not item.error and would_loop(person, target, planned):
            item.error = "این تغییر حلقه می‌سازد: بالادست جدید زیرمجموعه همین فرد است."
        if not item.error:
            planned[person.pk] = target.pk
        preview.items.append(item)
    return preview


def read_pairs(name: str, content: bytes) -> list[tuple[str, str]]:
    from identity.hr_import import read_table

    headers, rows = read_table(name, content)
    if len(headers) < 2:
        raise BulkError("فایل باید دو ستون «کد فرد» و «کد بالادست» داشته باشد.")
    a, b = headers[0], headers[1]
    return [(r[a].strip(), r[b].strip()) for r in rows if r[a].strip()]


# --- apply / undo -------------------------------------------------------------------------------------


def _set(kind: str, ref: dict[str, Any], person_id: int, value: Any) -> None:
    if kind == BulkKind.SET_SUPERIOR:
        PersonPosition.objects.filter(pk=ref["row"]).update(reports_to_id=value, updated_at=timezone.now())
    elif kind == BulkKind.SET_SHIFT_SUPERVISOR:
        PersonPosition.objects.filter(pk=ref["row"]).update(
            shift_supervisor_id=value, updated_at=timezone.now()
        )
    elif kind == BulkKind.SET_SHIFT:
        Person.objects.filter(pk=person_id).update(shift_id=value, updated_at=timezone.now())


def _current(kind: str, ref: dict[str, Any], person_id: int) -> Any:
    if kind == BulkKind.SET_SUPERIOR:
        return PersonPosition.objects.filter(pk=ref["row"]).values_list("reports_to_id", flat=True).first()
    if kind == BulkKind.SET_SHIFT_SUPERVISOR:
        return (
            PersonPosition.objects.filter(pk=ref["row"]).values_list("shift_supervisor_id", flat=True).first()
        )
    if kind == BulkKind.SET_SHIFT:
        return Person.objects.filter(pk=person_id).values_list("shift_id", flat=True).first()
    return None


@transaction.atomic
def apply(*, actor: Person, preview: Preview, filters: dict[str, Any] | None = None) -> BulkOperation:
    items = preview.ok_items
    if not items:
        raise BulkError("هیچ ردیف قابل اعمالی وجود ندارد.")
    now = timezone.now()
    changes = []
    for item in items:
        entry = {"person": item.person.pk, "before": item.before, "after": item.after}
        if preview.kind == BulkKind.MOVE_UNIT:
            old = PersonPosition.objects.select_for_update().get(pk=item.before["row"])
            old.ends_on = _today() - timedelta(days=1)
            old.save(update_fields=["ends_on", "updated_at"])
            new = PersonPosition.objects.create(
                person_id=item.person.pk, position_id=item.after["value"], is_primary=old.is_primary
            )
            entry["after"] = {"row": new.pk, "value": new.position_id}
        else:
            _set(preview.kind, item.after, item.person.pk, item.after["value"])
        changes.append(entry)
    op = BulkOperation.objects.create(
        actor=actor,
        kind=preview.kind,
        filter=filters or {},
        changes=changes,
        applied_at=now,
        undo_until=now + timedelta(hours=get_int("bulk.undo_hours")),
    )
    log_event(
        "bulk.applied",
        actor=actor,
        obj=op,
        before={"count": len(changes)},
        after={"kind": preview.kind, "count": len(changes), "changes": changes},
    )
    return op


@transaction.atomic
def undo(*, actor: Person, op: BulkOperation) -> dict[str, int]:
    op = BulkOperation.objects.select_for_update().get(pk=op.pk)
    now = timezone.now()
    if op.undone_at is not None:
        raise BulkError("این عملیات قبلاً برگردانده شده است.")
    if op.undo_until is None or now > op.undo_until:
        raise BulkError("مهلت بازگردانی این عملیات تمام شده است.")
    restored = conflicts = 0
    for entry in op.changes:
        person_id, before, after = entry["person"], entry["before"], entry["after"]
        if op.kind == BulkKind.MOVE_UNIT:
            new = PersonPosition.objects.filter(pk=after["row"], ends_on__isnull=True).first()
            if new is None:
                conflicts += 1
                continue
            # Ending it "yesterday" means it no longer counts from today (rows are never deleted).
            new.ends_on = _today() - timedelta(days=1)
            new.save(update_fields=["ends_on", "updated_at"])
            PersonPosition.objects.filter(pk=before["row"]).update(ends_on=None, updated_at=now)
            restored += 1
            continue
        if _current(op.kind, after, person_id) != after["value"]:
            conflicts += 1  # someone changed it since: leave it alone
            continue
        _set(op.kind, before, person_id, before["value"])
        restored += 1
    op.undone_at = now
    op.save(update_fields=["undone_at"])
    result = {"restored": restored, "conflicts": conflicts}
    log_event("bulk.undone", actor=actor, obj=op, after=result | {"kind": op.kind})
    return result
