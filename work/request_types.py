"""Request types (section 6.1) and per-post home buttons: admin data, nothing hard-coded.

Every change runs in one transaction with an activity event. CSV/Excel import always shows a
preview first; `apply_import` re-validates and applies all rows or none.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.db import transaction
from openpyxl import Workbook, load_workbook

from core.activity import log_event, snapshot
from core.config import get_int, get_setting
from core.text import normalize_fa
from org.models import Position, Unit
from work.models import ButtonStyle, Priority, RequestType, TypeAction

if TYPE_CHECKING:
    from identity.models import Person


class RequestTypeError(ValueError):
    """A Persian message for the admin."""


TYPE_FIELDS = [
    "code",
    "name",
    "icon",
    "responder_unit_id",
    "due_hours",
    "default_priority",
    "needs_supervisor_approval",
    "big_button",
    "button_style",
    "action",
    "sort_order",
    "status",
]
CODE_RE = re.compile(r"^[a-z0-9_-]{2,40}$")
ICONS = (
    "wrench",
    "triangle-alert",
    "sparkles",
    "monitor",
    "shield-alert",
    "file-text",
    "truck",
    "box",
    "zap",
    "droplet",
    "flame",
    "users",
)
# Columns of the CSV/Excel file (same as starter_packs/tile_factory/request_types.csv).
FILE_COLUMNS = [
    "code",
    "title_fa",
    "icon",
    "responding_unit_fa",
    "default_priority",
    "needs_approval",
    "due_normal_hours",
    "due_important_hours",
    "due_urgent_hours",
    "button_style",
    "action",
    "note",
]
YES = {"yes", "y", "1", "true", "بله", "آری", "دارد"}
NO = {"no", "n", "0", "false", "خیر", "نه", "ندارد"}


def default_due_hours() -> dict[str, float]:
    return {k: float(v) for k, v in dict(get_setting("task.default_due_hours")).items()}


def due_hours_for(rtype: RequestType, priority: str) -> float:
    hours = {**default_due_hours(), **(rtype.due_hours or {})}
    return float(hours.get(priority, hours.get(Priority.NORMAL, 24)))


# --- validation -----------------------------------------------------------------------------------


def _key(text: str) -> str:
    """Loose match key for unit/post names: Persian-normalized, no punctuation or spaces."""
    return re.sub(r"[\W_]+", "", normalize_fa(text or ""))


def resolve_unit(name: str) -> Unit | None:
    """Find the responding unit by unit name, or by a post title (its unit), loosely matched."""
    wanted = _key(name)
    if not wanted:
        return None
    for unit in Unit.objects.filter(status="active").order_by("id"):
        if _key(unit.name) == wanted:
            return unit
    for pos in Position.objects.filter(status="active").select_related("unit").order_by("id"):
        if _key(pos.title) == wanted:
            return pos.unit
    stripped = re.sub(r"^(مدیر|رئیس|سرپرست)", "", wanted)
    for unit in Unit.objects.filter(status="active").order_by("id"):
        if _key(unit.name) == stripped:
            return unit
    return None


def _number(value: Any, label: str, errors: list[str]) -> float | None:
    text = normalize_fa(str(value or "")).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        errors.append(f"{label} باید عدد باشد.")
        return None
    if number <= 0 or number > 24 * 30:
        errors.append(f"{label} باید بین ۰ و ۷۲۰ ساعت باشد.")
        return None
    return number


def _flag(value: Any, default: bool, label: str, errors: list[str]) -> bool:
    text = normalize_fa(str(value or "")).strip().lower()
    if not text:
        return default
    if text in YES:
        return True
    if text in NO:
        return False
    errors.append(f"مقدار «{label}» باید بله یا خیر باشد.")
    return default


def clean_type(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate one type given as form/import fields. Returns (clean values, Persian errors)."""
    errors: list[str] = []
    code = str(data.get("code", "")).strip().lower()
    if not CODE_RE.match(code):
        errors.append("کد باید ۲ تا ۴۰ حرف انگلیسی کوچک، عدد، - یا _ باشد.")
    name = str(data.get("name", "")).strip()
    if not name:
        errors.append("عنوان لازم است.")
    icon = str(data.get("icon", "") or "file-text").strip()
    if not re.match(r"^[a-z0-9-]{1,40}$", icon):
        errors.append("نام آیکن معتبر نیست.")
    priority = str(data.get("default_priority", "") or Priority.NORMAL).strip()
    if priority not in Priority.values:
        errors.append("اولویت پیش‌فرض باید عادی، مهم یا فوری باشد.")
    style = str(data.get("button_style", "") or ButtonStyle.DEFAULT).strip()
    if style not in ButtonStyle.values:
        errors.append("رنگ دکمه معتبر نیست.")
    action = str(data.get("action", "") or TypeAction.REQUEST).strip()
    if action not in TypeAction.values:
        errors.append("عملکرد دکمه معتبر نیست.")
    due: dict[str, float] = {}
    for prio, label in (
        (Priority.URGENT, "موعد فوری"),
        (Priority.IMPORTANT, "موعد مهم"),
        (Priority.NORMAL, "موعد عادی"),
    ):
        value = _number(data.get(f"due_{prio}"), label, errors)
        if value is not None:
            due[str(prio)] = value
    unit: Unit | None = None
    unit_id = data.get("responder_unit_id")
    unit_name = str(data.get("responder_unit_name", "") or "").strip()
    if unit_id:
        unit = Unit.objects.filter(pk=unit_id, status="active").first()
        if unit is None:
            errors.append("واحد پاسخگو پیدا نشد.")
    elif unit_name:
        unit = resolve_unit(unit_name)
        if unit is None:
            errors.append(f"واحد پاسخگوی «{unit_name}» در درخت سازمانی پیدا نشد.")
    try:
        sort_order = int(normalize_fa(str(data.get("sort_order", 0) or 0)))
    except ValueError:
        sort_order = 0
        errors.append("ترتیب باید عدد باشد.")
    clean = {
        "code": code,
        "name": name[:120],
        "icon": icon,
        "responder_unit": unit,
        "due_hours": due,
        "default_priority": priority,
        "needs_supervisor_approval": _flag(data.get("needs_approval"), True, "نیاز به تأیید", errors)
        if not isinstance(data.get("needs_approval"), bool)
        else bool(data["needs_approval"]),
        "big_button": bool(data.get("big_button", True)),
        "button_style": style,
        "action": action,
        "sort_order": sort_order,
    }
    return clean, errors


# --- create / edit / disable / reorder ------------------------------------------------------------


def _snap(rtype: RequestType) -> dict[str, Any]:
    return snapshot(rtype, TYPE_FIELDS)


@transaction.atomic
def save_type(
    *, actor: Person | None, clean: dict[str, Any], rtype: RequestType | None = None
) -> RequestType:
    other = RequestType.objects.filter(code=clean["code"])
    if rtype is not None:
        other = other.exclude(pk=rtype.pk)
    if other.exists():
        raise RequestTypeError(f"کد «{clean['code']}» قبلاً استفاده شده است.")
    if rtype is None:
        last = RequestType.objects.order_by("-sort_order").values_list("sort_order", flat=True).first()
        if not clean.get("sort_order"):
            clean = {**clean, "sort_order": (last or 0) + 1}
        rtype = RequestType.objects.create(**clean)
        log_event("request_type.created", actor=actor, obj=rtype, after=_snap(rtype))
        return rtype
    before = _snap(rtype)
    old_code = rtype.code
    for key, value in clean.items():
        setattr(rtype, key, value)
    rtype.save()
    if old_code != rtype.code:
        _rename_button_code(old_code, rtype.code)
    log_event("request_type.updated", actor=actor, obj=rtype, before=before, after=_snap(rtype))
    return rtype


def _rename_button_code(old: str, new: str) -> None:
    for pos in Position.objects.filter(home_buttons__contains=[old]):
        pos.home_buttons = [new if c == old else c for c in pos.home_buttons]
        pos.save(update_fields=["home_buttons", "updated_at"])


@transaction.atomic
def set_active(*, actor: Person | None, rtype: RequestType, active: bool) -> RequestType:
    before = _snap(rtype)
    rtype.status = "active" if active else "inactive"
    rtype.save(update_fields=["status", "updated_at"])
    log_event(
        "request_type.enabled" if active else "request_type.disabled",
        actor=actor,
        obj=rtype,
        before=before,
        after=_snap(rtype),
    )
    return rtype


@transaction.atomic
def move(*, actor: Person | None, rtype: RequestType, direction: int) -> None:
    """Swap with the neighbour above (-1) or below (+1) and renumber 1..n."""
    ordered = list(RequestType.objects.order_by("sort_order", "id"))
    index = next(i for i, t in enumerate(ordered) if t.pk == rtype.pk)
    target = index + direction
    if not 0 <= target < len(ordered):
        return
    ordered[index], ordered[target] = ordered[target], ordered[index]
    before = [t.code for t in RequestType.objects.order_by("sort_order", "id")]
    for number, item in enumerate(ordered, start=1):
        if item.sort_order != number:
            RequestType.objects.filter(pk=item.pk).update(sort_order=number)
    log_event(
        "request_type.reordered",
        actor=actor,
        object_type="work.requesttype",
        object_id="order",
        before=before,
        after=[t.code for t in ordered],
    )


# --- CSV / Excel ----------------------------------------------------------------------------------


def _row_to_fields(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row.get("code", ""),
        "name": row.get("title_fa", "") or row.get("name", ""),
        "icon": row.get("icon", ""),
        "responder_unit_name": row.get("responding_unit_fa", ""),
        "default_priority": row.get("default_priority", ""),
        "needs_approval": row.get("needs_approval", ""),
        "due_normal": row.get("due_normal_hours", ""),
        "due_important": row.get("due_important_hours", ""),
        "due_urgent": row.get("due_urgent_hours", ""),
        "button_style": row.get("button_style", "")
        or (ButtonStyle.DANGER if str(row.get("default_priority", "")).strip() == "urgent" else ""),
        "action": row.get("action", "")
        or (TypeAction.FORMS if str(row.get("code", "")).strip() == "other_request" else ""),
    }


def read_file(name: str, content: bytes) -> list[dict[str, Any]]:
    """Rows of a CSV (UTF-8, with or without BOM) or Excel file, keyed by the header row."""
    if name.lower().endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if not rows:
            return []
        header = [str(h or "").strip() for h in rows[0]]
        return [
            {header[i]: ("" if v is None else str(v)) for i, v in enumerate(r) if i < len(header)}
            for r in rows[1:]
            if any(v not in (None, "") for v in r)
        ]
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RequestTypeError("فایل باید با کدگذاری UTF-8 ذخیره شده باشد.") from None
    return [r for r in csv.DictReader(io.StringIO(text)) if any((v or "").strip() for v in r.values())]


@dataclass
class ImportRow:
    line: int
    code: str
    name: str
    action: str  # new | changed | same | error
    errors: list[str] = field(default_factory=list)
    clean: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImportPreview:
    rows: list[ImportRow]

    @property
    def counts(self) -> dict[str, int]:
        result = {"new": 0, "changed": 0, "same": 0, "error": 0}
        for row in self.rows:
            result[row.action] += 1
        return result

    @property
    def ok(self) -> bool:
        return self.counts["error"] == 0 and bool(self.rows)


def _differs(rtype: RequestType, clean: dict[str, Any]) -> bool:
    for key, value in clean.items():
        if key == "sort_order":
            continue
        current = getattr(rtype, key)
        if key == "responder_unit":
            if (current.pk if current else None) != (value.pk if value else None):
                return True
        elif current != value:
            return True
    return False


def preview_import(rows: list[dict[str, Any]]) -> ImportPreview:
    result: list[ImportRow] = []
    seen: set[str] = set()
    for number, raw in enumerate(rows, start=2):
        clean, errors = clean_type(_row_to_fields(raw))
        code = clean["code"]
        if code in seen:
            errors.append("این کد در فایل تکرار شده است.")
        seen.add(code)
        existing = RequestType.objects.filter(code=code).first()
        if errors:
            action = "error"
        elif existing is None:
            action = "new"
        else:
            action = "changed" if _differs(existing, clean) else "same"
        result.append(ImportRow(number, code, clean["name"], action, errors, clean))
    return ImportPreview(result)


@transaction.atomic
def apply_import(*, actor: Person | None, rows: list[dict[str, Any]]) -> ImportPreview:
    preview = preview_import(rows)
    if not preview.ok:
        raise RequestTypeError("فایل خطا دارد؛ هیچ تغییری اعمال نشد.")
    for row in preview.rows:
        existing = RequestType.objects.filter(code=row.code).first()
        clean = {k: v for k, v in row.clean.items() if not (existing and k == "sort_order")}
        if existing is None:
            save_type(actor=actor, clean=clean)
        elif row.action == "changed":
            save_type(actor=actor, clean=clean, rtype=existing)
    log_event(
        "request_type.imported",
        actor=actor,
        object_type="work.requesttype",
        object_id="import",
        after=preview.counts,
    )
    return preview


def export_rows() -> list[dict[str, Any]]:
    rows = []
    for t in RequestType.objects.select_related("responder_unit").order_by("sort_order", "id"):
        due = t.due_hours or {}
        rows.append(
            {
                "code": t.code,
                "title_fa": t.name,
                "icon": t.icon,
                "responding_unit_fa": t.responder_unit.name if t.responder_unit else "",
                "default_priority": t.default_priority,
                "needs_approval": "yes" if t.needs_supervisor_approval else "no",
                "due_normal_hours": due.get("normal", ""),
                "due_important_hours": due.get("important", ""),
                "due_urgent_hours": due.get("urgent", ""),
                "button_style": t.button_style,
                "action": t.action,
                "note": "" if t.status == "active" else "inactive",
            }
        )
    return rows


def rows_to_csv(rows: list[dict[str, Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=FILE_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return ("﻿" + out.getvalue()).encode("utf-8")


def rows_to_xlsx(rows: list[dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None  # noqa: S101
    ws.title = "request_types"
    ws.sheet_view.rightToLeft = True
    ws.append(FILE_COLUMNS)
    for row in rows:
        ws.append([row.get(c, "") for c in FILE_COLUMNS])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# --- home buttons (max N per post) ----------------------------------------------------------------


def max_buttons() -> int:
    return get_int("home.max_buttons")


def clean_buttons(codes: list[str]) -> list[str]:
    seen: list[str] = []
    for code in codes:
        code = code.strip()
        if code and code not in seen:
            seen.append(code)
    if len(seen) > max_buttons():
        raise RequestTypeError(f"هر پست حداکثر {max_buttons()} دکمه بزرگ دارد.")
    known = set(RequestType.objects.filter(code__in=seen).values_list("code", flat=True))
    unknown = [c for c in seen if c not in known]
    if unknown:
        raise RequestTypeError(f"نوع درخواست ناشناخته: {'، '.join(unknown)}")
    return seen


@transaction.atomic
def set_buttons(*, actor: Person | None, position: Position, codes: list[str]) -> Position:
    buttons = clean_buttons(codes)
    before = list(position.home_buttons or [])
    if before == buttons:
        return position
    position.home_buttons = buttons
    position.save(update_fields=["home_buttons", "updated_at"])
    log_event("position.home_buttons", actor=actor, obj=position, before=before, after=buttons)
    return position


@transaction.atomic
def copy_buttons(*, actor: Person | None, source: Position, targets: list[Position]) -> int:
    changed = 0
    for target in targets:
        if target.pk == source.pk:
            continue
        if list(target.home_buttons or []) != list(source.home_buttons or []):
            set_buttons(actor=actor, position=target, codes=list(source.home_buttons or []))
            changed += 1
    return changed


def buttons_for(position: Position | None) -> list[RequestType]:
    """Active request types of a post's home buttons, in the post's order."""
    if position is None:
        return []
    codes = list(position.home_buttons or [])[: max_buttons()]
    types = {t.code: t for t in RequestType.objects.filter(code__in=codes, status="active")}
    return [types[c] for c in codes if c in types]
