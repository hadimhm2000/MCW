"""Organization services: positions and the `position_paths` closure table.

All writes run in one transaction and write an activity event (AGENTS.md rule 3).
A DB trigger (migration org 0002) is a second line of defence against loops.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.models import RecordStatus
from org.models import Position, PositionChange, PositionPath, Unit

if TYPE_CHECKING:
    from identity.models import Person

POSITION_AUDIT_FIELDS = [
    "title",
    "level",
    "unit_id",
    "parent_position_id",
    "template_id",
    "is_shift_position",
    "is_complete",
    "status",
    "home_buttons",
]


class OrgError(ValueError):
    """A rule of the organization tree was broken. The message is safe to show (Persian)."""


def _snap(position: Position) -> dict[str, Any]:
    return {f: getattr(position, f) for f in POSITION_AUDIT_FIELDS}


def _record_change(actor: Person | None, position: Position, before: Any, after: Any, action: str) -> None:
    PositionChange.objects.create(actor=actor, object=f"position:{position.pk}", before=before, after=after)
    log_event(action, actor=actor, obj=position, unit=position.unit, before=before, after=after)


def descendant_ids(position: Position) -> set[int]:
    return set(PositionPath.objects.filter(ancestor=position).values_list("descendant_id", flat=True))


def ancestor_ids(position: Position) -> list[int]:
    return list(
        PositionPath.objects.filter(descendant=position, depth__gt=0)
        .order_by("-depth")
        .values_list("ancestor_id", flat=True)
    )


def _insert_paths_for_new(position: Position) -> None:
    rows = [PositionPath(ancestor=position, descendant=position, depth=0)]
    if position.parent_position_id:
        for path in PositionPath.objects.filter(descendant_id=position.parent_position_id):
            rows.append(PositionPath(ancestor_id=path.ancestor_id, descendant=position, depth=path.depth + 1))
    PositionPath.objects.bulk_create(rows)


def check_parent(position: Position | None, parent: Position | None, *, is_board: bool = False) -> None:
    """Validate a parent choice: no loops, inactive parents or orphans (section 3.5)."""
    if parent is None:
        if not is_board:
            raise OrgError("هر پست به‌جز هیئت مدیره باید بالادست داشته باشد.")
        return
    if not parent.is_active:
        raise OrgError("بالادست انتخاب‌شده غیرفعال است.")
    if (
        position is not None
        and position.pk is not None
        and (parent.pk == position.pk or parent.pk in descendant_ids(position))
    ):
        raise OrgError("این بالادست باعث حلقه در درخت می‌شود: پست نمی‌تواند زیرمجموعه خودش باشد.")


@transaction.atomic
def create_position(
    *,
    actor: Person | None,
    unit: Unit,
    title: str,
    level: str,
    template_id: int,
    parent: Position | None,
    is_board: bool = False,
    is_shift_position: bool = False,
    is_complete: bool = True,
    home_buttons: list[Any] | None = None,
    sort_order: int = 0,
) -> Position:
    title = title.strip()
    if not title:
        raise OrgError("عنوان پست خالی است.")
    check_parent(None, parent, is_board=is_board)
    position = Position.objects.create(
        unit=unit,
        title=title,
        level=level,
        template_id=template_id,
        parent_position=parent,
        is_board=is_board,
        is_shift_position=is_shift_position,
        is_complete=is_complete,
        home_buttons=home_buttons or [],
        sort_order=sort_order,
        created_by=actor,
    )
    _insert_paths_for_new(position)
    _record_change(actor, position, None, _snap(position), "position.created")
    return position


@transaction.atomic
def move_position(*, actor: Person | None, position: Position, new_parent: Position) -> Position:
    """Change the direct upstream of a position and rebuild the paths of its subtree."""
    position = Position.objects.select_for_update().get(pk=position.pk)
    check_parent(position, new_parent, is_board=position.is_board)
    before = _snap(position)
    subtree = descendant_ids(position)
    # Remove links from the old ancestors to every node of the subtree.
    PositionPath.objects.filter(descendant_id__in=subtree).exclude(ancestor_id__in=subtree).delete()
    position.parent_position = new_parent
    position.save(update_fields=["parent_position", "updated_at"])
    # Link every new ancestor to every node of the subtree.
    new_ancestors = list(
        PositionPath.objects.filter(descendant=new_parent).values_list("ancestor_id", "depth")
    )
    inner = list(PositionPath.objects.filter(ancestor=position).values_list("descendant_id", "depth"))
    PositionPath.objects.bulk_create(
        [
            PositionPath(ancestor_id=anc, descendant_id=desc, depth=anc_depth + desc_depth + 1)
            for anc, anc_depth in new_ancestors
            for desc, desc_depth in inner
        ]
    )
    _record_change(actor, position, before, _snap(position), "position.moved")
    return position


@transaction.atomic
def update_position(*, actor: Person | None, position: Position, **changes: Any) -> Position:
    """Edit fields of a position (not the parent: use move_position)."""
    allowed = {
        "title",
        "level",
        "template_id",
        "is_shift_position",
        "is_complete",
        "home_buttons",
        "unit_id",
        "sort_order",
    }
    unknown = set(changes) - allowed
    if unknown:
        raise OrgError(f"فیلد نامعتبر: {', '.join(sorted(unknown))}")
    position = Position.objects.select_for_update().get(pk=position.pk)
    before = _snap(position)
    for key, value in changes.items():
        setattr(position, key, value)
    if not position.title.strip():
        raise OrgError("عنوان پست خالی است.")
    position.save()
    after = _snap(position)
    if after != before:
        _record_change(actor, position, before, after, "position.updated")
    return position


@transaction.atomic
def deactivate_position(*, actor: Person | None, position: Position) -> Position:
    """Positions are never deleted (section 3.5). A post with people or active children must be
    emptied or moved first, so that nobody is left without a path to the top."""
    position = Position.objects.select_for_update().get(pk=position.pk)
    if not position.is_active:
        return position
    if position.assignments.filter(ends_on__isnull=True, person__status="active").exists():
        raise OrgError("این پست فرد فعال دارد؛ ابتدا افراد را جابه‌جا کنید.")
    if position.children.filter(status=RecordStatus.ACTIVE).exists():
        raise OrgError("این پست زیرمجموعه فعال دارد؛ ابتدا آن‌ها را جابه‌جا یا غیرفعال کنید.")
    before = _snap(position)
    position.status = RecordStatus.INACTIVE
    position.deleted_at = timezone.now()
    position.save(update_fields=["status", "deleted_at", "updated_at"])
    _record_change(actor, position, before, _snap(position), "position.deactivated")
    return position


@transaction.atomic
def rebuild_paths() -> int:
    """Rebuild the whole closure table from parent links (repair tool). Returns the row count."""
    PositionPath.objects.all().delete()
    parents = dict(Position.objects.values_list("id", "parent_position_id"))
    rows: list[PositionPath] = []
    for pid in parents:
        depth, seen = 0, set()
        current: int | None = pid
        while current is not None:
            if current in seen:
                raise OrgError("حلقه در درخت پیدا شد.")
            seen.add(current)
            rows.append(PositionPath(ancestor_id=current, descendant_id=pid, depth=depth))
            current = parents.get(current)
            depth += 1
    PositionPath.objects.bulk_create(rows)
    return len(rows)


@transaction.atomic
def create_unit(
    *, actor: Person | None, name: str, kind: str, parent: Unit | None, sort_order: int = 0
) -> Unit:
    name = name.strip()
    if not name:
        raise OrgError("نام واحد خالی است.")
    unit = Unit.objects.create(name=name, kind=kind, parent=parent, sort_order=sort_order)
    log_event(
        "unit.created",
        actor=actor,
        obj=unit,
        unit=unit,
        after={"name": name, "kind": kind, "parent_id": unit.parent_id},
    )
    return unit
