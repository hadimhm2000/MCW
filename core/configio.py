"""Factory configuration as data: starter packs, export and import (JSON or Excel).

One format ("karghahyar-config") is used for starter packs and for copying a configuration from
one factory to another. Loading is idempotent: rows are matched by natural keys (unit name under
its parent, post title under its parent post, shift name, template code, holiday date), existing
rows are never duplicated or overwritten, and a preview (plan) is always available first.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import transaction
from openpyxl import Workbook, load_workbook

from core.activity import log_event
from core.config import SettingError, set_setting, validate
from core.models import Holiday
from core.settings_registry import BY_KEY
from org import services as org_services
from org.models import (
    Permission,
    PermissionTemplate,
    Position,
    PositionLevel,
    Scope,
    Shift,
    TemplatePermission,
    Unit,
    UnitKind,
)

if TYPE_CHECKING:
    from identity.models import Person

FORMAT = "karghahyar-config"
SECTIONS = ("templates", "shifts", "units", "request_types", "positions", "settings", "holidays")


@dataclass(frozen=True)
class ExtraSection:
    """A section owned by another app (forms, letterheads...): list of dicts in JSON,
    one JSON cell per row in Excel."""

    validate: Callable[[list[Any], list[str]], None]
    run: Callable[..., None]  # (items, plan, *, actor, apply)
    export: Callable[[], list[dict[str, Any]]]


EXTRA_SECTIONS: dict[str, ExtraSection] = {}


def register_section(name: str, section: ExtraSection) -> None:
    EXTRA_SECTIONS[name] = section


class ConfigError(ValueError):
    """The configuration file is invalid. The message is safe to show (Persian)."""


@dataclass
class Plan:
    create: list[str] = field(default_factory=list)
    existing: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> dict[str, int]:
        return {"create": len(self.create), "existing": len(self.existing), "errors": len(self.errors)}


# --- packs --------------------------------------------------------------------


def packs_dir() -> Path:
    return Path(settings.STARTER_PACKS_DIR)


def available_packs() -> list[tuple[str, str]]:
    result = []
    for pack_file in sorted(packs_dir().glob("*/pack.json")):
        data = json.loads(pack_file.read_text(encoding="utf-8"))
        result.append((pack_file.parent.name, str(data.get("title", pack_file.parent.name))))
    return result


def read_pack(name: str) -> dict[str, Any]:
    if name not in {n for n, _ in available_packs()}:
        raise ConfigError("بسته شروع پیدا نشد.")
    return dict(json.loads((packs_dir() / name / "pack.json").read_text(encoding="utf-8")))


# --- validation ------------------------------------------------------------------


def validate_config(data: Any) -> list[str]:
    """Structural validation report (Persian messages). Empty list = valid."""
    errors: list[str] = []
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return ["فایل پیکربندی معتبر نیست (قالب ناشناخته)."]
    for section in SECTIONS:
        expected: type = dict if section == "settings" else list
        if not isinstance(data.get(section, expected()), expected):
            errors.append(f"بخش «{section}» ساختار درستی ندارد.")
    if errors:
        return errors
    template_codes = set(PermissionTemplate.objects.values_list("code", flat=True))
    perm_keys = set(Permission.objects.values_list("key", flat=True))
    for tpl in data.get("templates", []):
        if not tpl.get("code") or not tpl.get("name"):
            errors.append("قالب بدون کد یا نام.")
            continue
        if tpl.get("base_scope", "self") not in Scope.values:
            errors.append(f"دامنه نامعتبر در قالب {tpl['code']}.")
        if tpl.get("copy_from") and tpl["copy_from"] not in template_codes:
            errors.append(f"قالب مبنا «{tpl['copy_from']}» وجود ندارد.")
        unknown = set(tpl.get("permissions", [])) | set(tpl.get("extra_permissions", []))
        for key in sorted(unknown - perm_keys):
            errors.append(f"اجازه ناشناخته «{key}» در قالب {tpl['code']}.")
        template_codes.add(tpl["code"])
    unit_keys: set[str] = set()
    for unit in data.get("units", []):
        if not unit.get("key") or not unit.get("name"):
            errors.append("واحد بدون کلید یا نام.")
            continue
        if unit.get("kind", "unit") not in UnitKind.values:
            errors.append(f"نوع واحد نامعتبر: {unit.get('kind')}.")
        if unit.get("parent") and unit["parent"] not in unit_keys:
            errors.append(f"واحد بالاتر «{unit['parent']}» برای «{unit['name']}» پیش از آن تعریف نشده است.")
        if unit["key"] in unit_keys:
            errors.append(f"کلید تکراری واحد: {unit['key']}.")
        unit_keys.add(unit["key"])
    type_codes = _validate_request_types(data.get("request_types", []), unit_keys, errors)
    pos_keys: set[str] = set()
    for pos in data.get("positions", []):
        title = pos.get("title", "")
        if not pos.get("key") or not title:
            errors.append("پست بدون کلید یا عنوان.")
            continue
        if pos["key"] in pos_keys:
            errors.append(f"کلید تکراری پست: {pos['key']}.")
        if pos.get("level", "staff") not in PositionLevel.values:
            errors.append(f"سطح نامعتبر برای «{title}».")
        if pos.get("template") not in template_codes:
            errors.append(f"قالب «{pos.get('template')}» برای «{title}» وجود ندارد.")
        if pos.get("unit") not in unit_keys:
            errors.append(f"واحد «{pos.get('unit')}» برای «{title}» تعریف نشده است.")
        parent = pos.get("parent")
        if parent is None and not pos.get("is_board"):
            errors.append(f"پست «{title}» بالادست ندارد (فقط هیئت مدیره بدون بالادست است).")
        if parent is not None and parent not in pos_keys:
            errors.append(f"بالادست «{parent}» برای «{title}» پیش از آن تعریف نشده است.")
        for code in pos.get("home_buttons", []) or []:
            if code not in type_codes:
                errors.append(f"دکمه «{code}» برای «{title}» نوع درخواست تعریف‌شده‌ای نیست.")
        pos_keys.add(pos["key"])
    for shift in data.get("shifts", []):
        if not shift.get("name"):
            errors.append("شیفت بدون نام.")
    for key, value in data.get("settings", {}).items():
        if key not in BY_KEY:
            errors.append(f"تنظیم ناشناخته: {key}.")
            continue
        try:
            validate(BY_KEY[key], value)
        except SettingError as exc:
            errors.append(f"مقدار نامعتبر برای {key}: {exc}")
    for holiday in data.get("holidays", []):
        try:
            date.fromisoformat(str(holiday.get("date")))
        except ValueError:
            errors.append(f"تاریخ تعطیل نامعتبر: {holiday.get('date')}.")
    for extra_name, extra in EXTRA_SECTIONS.items():
        items = data.get(extra_name, [])
        if not isinstance(items, list):
            errors.append(f"بخش «{extra_name}» ساختار درستی ندارد.")
        else:
            extra.validate(items, errors)
    return errors


def _validate_request_types(items: list[Any], unit_keys: set[str], errors: list[str]) -> set[str]:
    """Check the request_types section; returns every code a home button may refer to."""
    from work.models import Priority, RequestType
    from work.request_types import CODE_RE

    codes = set(RequestType.objects.values_list("code", flat=True))
    for item in items:
        code = str(item.get("code", ""))
        if not CODE_RE.match(code) or not item.get("name"):
            errors.append(f"نوع درخواست «{code or item.get('name', '')}» کد یا عنوان معتبر ندارد.")
            continue
        if item.get("responder_unit") and item["responder_unit"] not in unit_keys:
            errors.append(f"واحد پاسخگوی «{item['name']}» تعریف نشده است.")
        if item.get("default_priority", "normal") not in Priority.values:
            errors.append(f"اولویت نامعتبر برای «{item['name']}».")
        for prio in Priority.values:
            value = item.get(f"due_{prio}")
            if value not in (None, "") and not (isinstance(value, int | float) and 0 < value <= 720):
                errors.append(f"موعد {prio} برای «{item['name']}» نامعتبر است.")
        codes.add(code)
    return codes


# --- plan / apply --------------------------------------------------------------------


def _parse_time(value: Any) -> time | None:
    return time.fromisoformat(str(value)) if value else None


def _run(data: dict[str, Any], *, actor: Person | None, apply: bool) -> Plan:
    plan = Plan(errors=validate_config(data))
    if not plan.ok:
        return plan

    for tpl in data.get("templates", []):
        exists = PermissionTemplate.objects.filter(code=tpl["code"]).first()
        if exists:
            plan.existing.append(f"قالب: {tpl['name']}")
            continue
        plan.create.append(f"قالب: {tpl['name']}")
        if apply:
            keys = set(tpl.get("permissions", []))
            if tpl.get("copy_from"):
                keys |= set(
                    TemplatePermission.objects.filter(template__code=tpl["copy_from"]).values_list(
                        "permission__key", flat=True
                    )
                )
            keys |= set(tpl.get("extra_permissions", []))
            new_tpl = PermissionTemplate.objects.create(
                code=tpl["code"], name=tpl["name"], base_scope=tpl.get("base_scope", "self"), is_system=False
            )
            for perm in Permission.objects.filter(key__in=keys):
                TemplatePermission.objects.create(template=new_tpl, permission=perm)
            log_event(
                "template.created",
                actor=actor,
                obj=new_tpl,
                after={"code": new_tpl.code, "permissions": sorted(keys)},
            )

    for shift in data.get("shifts", []):
        if Shift.objects.filter(name=shift["name"]).exists():
            plan.existing.append(f"شیفت: {shift['name']}")
            continue
        plan.create.append(f"شیفت: {shift['name']}")
        if apply:
            new_shift = Shift.objects.create(
                name=shift["name"],
                start_time=_parse_time(shift.get("start_time")),
                end_time=_parse_time(shift.get("end_time")),
                crosses_midnight=bool(shift.get("crosses_midnight")),
                works_on_holidays=bool(shift.get("works_on_holidays", True)),
            )
            log_event("shift.created", actor=actor, obj=new_shift, after={"name": new_shift.name})

    unit_map: dict[str, Unit | None] = {}
    for unit in data.get("units", []):
        parent = unit_map.get(unit.get("parent")) if unit.get("parent") else None
        parent_missing = unit.get("parent") and parent is None
        found = None
        if not parent_missing:
            found = Unit.objects.filter(name=unit["name"], parent=parent, status="active").first()
        if found:
            plan.existing.append(f"واحد: {unit['name']}")
            unit_map[unit["key"]] = found
            continue
        plan.create.append(f"واحد: {unit['name']}")
        unit_map[unit["key"]] = (
            org_services.create_unit(
                actor=actor,
                name=unit["name"],
                kind=unit.get("kind", "unit"),
                parent=parent,
                sort_order=int(unit.get("sort_order", 0)),
            )
            if apply
            else None
        )

    _run_request_types(data.get("request_types", []), unit_map, plan, actor=actor, apply=apply)

    templates = {t.code: t for t in PermissionTemplate.objects.all()}
    pos_map: dict[str, Position | None] = {}
    for pos in data.get("positions", []):
        parent_pos = pos_map.get(pos.get("parent")) if pos.get("parent") else None
        parent_missing = pos.get("parent") and parent_pos is None
        found_pos: Position | None = None
        if not parent_missing:
            found_pos = Position.objects.filter(
                title=pos["title"],
                parent_position=parent_pos,
                is_board=bool(pos.get("is_board")),
                status="active",
            ).first()
        if found_pos:
            plan.existing.append(f"پست: {pos['title']}")
            pos_map[pos["key"]] = found_pos
            continue
        plan.create.append(f"پست: {pos['title']}")
        if apply:
            unit_obj = unit_map[pos["unit"]]
            assert unit_obj is not None  # noqa: S101 (validated above)
            pos_map[pos["key"]] = org_services.create_position(
                actor=actor,
                unit=unit_obj,
                title=pos["title"],
                level=pos.get("level", "staff"),
                template_id=templates[pos["template"]].pk,
                parent=parent_pos,
                is_board=bool(pos.get("is_board")),
                is_shift_position=bool(pos.get("is_shift_position")),
                home_buttons=list(pos.get("home_buttons", [])),
                sort_order=int(pos.get("sort_order", 0)),
            )
        else:
            pos_map[pos["key"]] = None

    for key, value in data.get("settings", {}).items():
        plan.create.append(f"تنظیم: {BY_KEY[key].label}")
        if apply:
            set_setting(key, value, actor=actor)

    for holiday in data.get("holidays", []):
        day = date.fromisoformat(str(holiday["date"]))
        if Holiday.objects.filter(date=day).exists():
            plan.existing.append(f"تعطیل: {day}")
            continue
        plan.create.append(f"تعطیل: {day} {holiday.get('title', '')}")
        if apply:
            new_holiday = Holiday.objects.create(date=day, title=str(holiday.get("title", ""))[:200])
            log_event("holiday.created", actor=actor, obj=new_holiday, after={"date": str(day)})
    for name, section in EXTRA_SECTIONS.items():
        section.run(data.get(name, []), plan, actor=actor, apply=apply)
    return plan


def _run_request_types(
    items: list[Any], unit_map: dict[str, Unit | None], plan: Plan, *, actor: Person | None, apply: bool
) -> None:
    from work.models import RequestType
    from work.request_types import save_type

    for item in items:
        if RequestType.objects.filter(code=item["code"]).exists():
            plan.existing.append(f"نوع درخواست: {item['name']}")
            continue
        plan.create.append(f"نوع درخواست: {item['name']}")
        if not apply:
            continue
        due = {p: float(item[f"due_{p}"]) for p in ("urgent", "important", "normal") if item.get(f"due_{p}")}
        save_type(
            actor=actor,
            clean={
                "code": item["code"],
                "name": str(item["name"])[:120],
                "icon": item.get("icon") or "file-text",
                "responder_unit": unit_map.get(item["responder_unit"])
                if item.get("responder_unit")
                else None,
                "due_hours": due,
                "default_priority": item.get("default_priority", "normal"),
                "needs_supervisor_approval": bool(item.get("needs_supervisor_approval", True)),
                "big_button": bool(item.get("big_button", True)),
                "button_style": item.get("button_style") or "default",
                "action": item.get("action") or "request",
                "sort_order": int(item.get("sort_order", 0) or 0),
            },
        )


def plan_config(data: dict[str, Any]) -> Plan:
    """Preview: what would be created, what already exists, and validation errors."""
    return _run(data, actor=None, apply=False)


@transaction.atomic
def apply_config(data: dict[str, Any], *, actor: Person | None, source: str = "import") -> Plan:
    """Apply in one transaction. Raises ConfigError (and changes nothing) on invalid data."""
    plan = _run(data, actor=actor, apply=False)
    if not plan.ok:
        raise ConfigError("؛ ".join(plan.errors[:5]))
    result = _run(data, actor=actor, apply=True)
    log_event("config.applied", actor=actor, object_type="config", object_id=source, after=result.summary())
    return result


def load_starter_pack(name: str, *, actor: Person | None, apply: bool) -> Plan:
    data = read_pack(name)
    return apply_config(data, actor=actor, source=f"pack:{name}") if apply else plan_config(data)


# --- export --------------------------------------------------------------------


def export_config() -> dict[str, Any]:
    """Current configuration in the same format as starter packs (no people, no secrets)."""
    from core.models import Setting

    units = list(Unit.objects.filter(status="active").order_by("id"))
    unit_keys = {u.pk: f"u{u.pk}" for u in units}
    ordered_units: list[Unit] = []
    seen: set[int] = set()

    def add_unit(u: Unit) -> None:
        if u.pk in seen:
            return
        if u.parent_id and u.parent_id in unit_keys:
            add_unit(next(x for x in units if x.pk == u.parent_id))
        seen.add(u.pk)
        ordered_units.append(u)

    for u in units:
        add_unit(u)

    positions = list(Position.objects.filter(status="active").select_related("template").order_by("id"))
    by_id = {p.pk: p for p in positions}
    ordered_pos: list[Position] = []
    done: set[int] = set()

    def add_pos(p: Position) -> None:
        if p.pk in done:
            return
        if p.parent_position_id in by_id:
            add_pos(by_id[p.parent_position_id])
        done.add(p.pk)
        ordered_pos.append(p)

    for p in positions:
        add_pos(p)

    from work.models import RequestType

    request_types = [
        {
            "code": t.code,
            "name": t.name,
            "icon": t.icon,
            "responder_unit": unit_keys.get(t.responder_unit_id) if t.responder_unit_id else None,
            "default_priority": t.default_priority,
            "needs_supervisor_approval": t.needs_supervisor_approval,
            "big_button": t.big_button,
            "button_style": t.button_style,
            "action": t.action,
            "sort_order": t.sort_order,
            **{f"due_{p}": (t.due_hours or {}).get(p) for p in ("urgent", "important", "normal")},
        }
        for t in RequestType.objects.filter(status="active").order_by("sort_order", "id")
    ]
    templates = []
    for tpl in PermissionTemplate.objects.filter(is_system=False, status="active").order_by("id"):
        keys = sorted(tpl.permissions.values_list("key", flat=True))
        templates.append(
            {"code": tpl.code, "name": tpl.name, "base_scope": tpl.base_scope, "permissions": keys}
        )
    return {
        "format": FORMAT,
        "version": 1,
        "name": "export",
        "title": "پیکربندی خروجی",
        "templates": templates,
        "shifts": [
            {
                "name": s.name,
                "start_time": s.start_time.isoformat(timespec="minutes") if s.start_time else "",
                "end_time": s.end_time.isoformat(timespec="minutes") if s.end_time else "",
                "crosses_midnight": s.crosses_midnight,
                "works_on_holidays": s.works_on_holidays,
            }
            for s in Shift.objects.filter(status="active").order_by("id")
        ],
        "units": [
            {
                "key": unit_keys[u.pk],
                "name": u.name,
                "kind": u.kind,
                "parent": unit_keys.get(u.parent_id) if u.parent_id else None,
                "sort_order": u.sort_order,
            }
            for u in ordered_units
        ],
        "request_types": request_types,
        "positions": [
            {
                "key": f"p{p.pk}",
                "title": p.title,
                "level": p.level,
                "template": p.template.code,
                "unit": unit_keys.get(p.unit_id),
                "parent": f"p{p.parent_position_id}" if p.parent_position_id in by_id else None,
                "is_board": p.is_board,
                "is_shift_position": p.is_shift_position,
                "home_buttons": p.home_buttons,
                "sort_order": p.sort_order,
            }
            for p in ordered_pos
        ],
        "settings": {
            s.key: s.value
            for s in Setting.objects.filter(scope="global").order_by("key")
            if s.key in BY_KEY and s.key != "factory.logo_file_id"
        },
        "holidays": [
            {"date": h.date.isoformat(), "title": h.title} for h in Holiday.objects.order_by("date")
        ],
        **{name: section.export() for name, section in EXTRA_SECTIONS.items()},
    }


# --- Excel ------------------------------------------------------------------------

_XLSX_COLUMNS: dict[str, list[str]] = {
    "templates": ["code", "name", "base_scope", "permissions"],
    "shifts": ["name", "start_time", "end_time", "crosses_midnight"],
    "units": ["key", "name", "kind", "parent", "sort_order"],
    "positions": [
        "key",
        "title",
        "level",
        "template",
        "unit",
        "parent",
        "is_board",
        "is_shift_position",
        "home_buttons",
        "sort_order",
    ],
    "request_types": [
        "code",
        "name",
        "icon",
        "responder_unit",
        "default_priority",
        "needs_supervisor_approval",
        "big_button",
        "button_style",
        "action",
        "sort_order",
        "due_urgent",
        "due_important",
        "due_normal",
    ],
    "holidays": ["date", "title"],
}
_LIST_COLUMNS = {"permissions", "home_buttons"}
_BOOL_COLUMNS = {
    "crosses_midnight",
    "is_board",
    "is_shift_position",
    "needs_supervisor_approval",
    "big_button",
}


def config_to_xlsx(data: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None  # noqa: S101
    ws.title = "info"
    ws.append(["format", data["format"]])
    ws.append(["version", data["version"]])
    for section, columns in _XLSX_COLUMNS.items():
        sheet = wb.create_sheet(section)
        sheet.sheet_view.rightToLeft = True
        sheet.append(columns)
        for row in data.get(section, []):
            values = []
            for col in columns:
                value = row.get(col)
                if col in _LIST_COLUMNS:
                    value = ",".join(value or [])
                values.append(value)
            sheet.append(values)
    for name in EXTRA_SECTIONS:
        sheet = wb.create_sheet(name)
        sheet.append(["json"])
        for row in data.get(name, []):
            text = json.dumps(row, ensure_ascii=False)
            if len(text) > 32000 and "logo" in row:  # an Excel cell holds 32,767 characters
                text = json.dumps({**row, "logo": ""}, ensure_ascii=False)
            sheet.append([text])
    sheet = wb.create_sheet("settings")
    sheet.append(["key", "value_json"])
    for key, value in data.get("settings", {}).items():
        sheet.append([key, json.dumps(value, ensure_ascii=False)])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _cell(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def xlsx_to_config(content: bytes) -> dict[str, Any]:
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ConfigError("فایل Excel قابل خواندن نیست.") from None
    data: dict[str, Any] = {"format": FORMAT, "version": 1, "settings": {}}
    for section, columns in _XLSX_COLUMNS.items():
        rows: list[dict[str, Any]] = []
        if section in wb.sheetnames:
            it = wb[section].iter_rows(values_only=True)
            header = [str(h) if h is not None else "" for h in next(it, ())]
            for raw in it:
                if not any(v not in (None, "") for v in raw):
                    continue
                row = {h: _cell(v) for h, v in zip(header, raw, strict=False) if h in columns}
                for col in _LIST_COLUMNS & row.keys():
                    row[col] = [x.strip() for x in str(row[col] or "").split(",") if x.strip()]
                for col in _BOOL_COLUMNS & row.keys():
                    row[col] = str(row[col]).strip().lower() in {"1", "true", "yes", "بله"}
                for col in ("key", "parent", "unit", "date", "start_time", "end_time", "responder_unit"):
                    if col in row and row[col] is not None:
                        row[col] = str(row[col])
                for col in ("parent", "responder_unit"):
                    if col in row and row[col] in ("", "None"):
                        row[col] = None
                rows.append(row)
        data[section] = rows
    for name in EXTRA_SECTIONS:
        items: list[Any] = []
        if name in wb.sheetnames:
            it = wb[name].iter_rows(values_only=True)
            next(it, None)
            for cell, *_rest in it:
                if cell:
                    try:
                        items.append(json.loads(str(cell)))
                    except json.JSONDecodeError:
                        raise ConfigError(f"یک ردیف بخش {name} JSON معتبر نیست.") from None
        data[name] = items
    if "settings" in wb.sheetnames:
        it = wb["settings"].iter_rows(values_only=True)
        next(it, None)
        for key, value in it:
            if key:
                try:
                    data["settings"][str(key)] = json.loads(str(value))
                except json.JSONDecodeError:
                    raise ConfigError(f"مقدار تنظیم {key} JSON معتبر نیست.") from None
    return data


def parse_upload(name: str, content: bytes) -> dict[str, Any]:
    if name.lower().endswith(".xlsx"):
        return xlsx_to_config(content)
    try:
        data = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ConfigError("فایل JSON معتبر نیست.") from None
    if not isinstance(data, dict):
        raise ConfigError("فایل JSON معتبر نیست.")
    return data
