"""Factory configuration as data: starter packs, export and import (JSON or Excel).

One format ("karghahyar-config") is used for starter packs and for copying a configuration from
one factory to another. Loading is idempotent: rows are matched by natural keys (unit name under
its parent, post title under its parent post, shift name, template code, holiday date), existing
rows are never duplicated or overwritten, and a preview (plan) is always available first.
"""

from __future__ import annotations

import io
import json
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
SECTIONS = ("templates", "shifts", "units", "positions", "settings", "holidays")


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
    return errors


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
    return plan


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
    "holidays": ["date", "title"],
}
_LIST_COLUMNS = {"permissions", "home_buttons"}
_BOOL_COLUMNS = {"crosses_midnight", "is_board", "is_shift_position"}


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
                for col in ("key", "parent", "unit", "date", "start_time", "end_time"):
                    if col in row and row[col] is not None:
                        row[col] = str(row[col])
                if "parent" in row and row["parent"] in ("", "None"):
                    row["parent"] = None
                rows.append(row)
        data[section] = rows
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
