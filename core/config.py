"""Typed access to the `settings` table: get_setting / set_setting / reset_setting."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.activity import log_event
from core.models import Setting
from core.settings_registry import BY_KEY, SettingDef

if TYPE_CHECKING:
    from identity.models import Person


class SettingError(ValueError):
    """Invalid setting key or value. The message is safe to show (Persian)."""


def _definition(key: str) -> SettingDef:
    try:
        return BY_KEY[key]
    except KeyError:
        raise SettingError(f"کلید تنظیم ناشناخته: {key}") from None


def validate(definition: SettingDef, value: Any) -> Any:
    """Check and coerce a value to the declared type. Raises SettingError."""
    t = definition.type
    if t == "int":
        if isinstance(value, bool):
            raise SettingError("عدد صحیح لازم است.")
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise SettingError("عدد صحیح لازم است.") from None
        if definition.min_value is not None and value < definition.min_value:
            raise SettingError(f"کمترین مقدار {definition.min_value} است.")
        if definition.max_value is not None and value > definition.max_value:
            raise SettingError(f"بیشترین مقدار {definition.max_value} است.")
        return value
    if t == "bool":
        if isinstance(value, str):
            value = value.strip().lower() in {"1", "true", "on", "yes", "بله"}
        return bool(value)
    if t == "str":
        if not isinstance(value, str):
            raise SettingError("متن لازم است.")
        return value.strip()
    if t == "choice":
        if value not in definition.choices:
            raise SettingError("گزینه نامعتبر است.")
        return value
    if t == "list":
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise SettingError("فهرستی از متن لازم است.")
        if definition.item_choices and any(v not in definition.item_choices for v in value):
            raise SettingError("یکی از گزینه‌های فهرست نامعتبر است.")
        return value
    if t == "dict":
        if not isinstance(value, dict):
            raise SettingError("ساختار JSON (شیء) لازم است.")
        return value
    raise SettingError("نوع تنظیم نامعتبر است.")


def get_setting(key: str, scope: str = "global") -> Any:
    """Return the stored value, or the declared default when nothing is stored."""
    definition = _definition(key)
    row = Setting.objects.filter(key=key, scope=scope).values_list("value", flat=True).first()
    if row is None:
        return definition.default
    try:
        return validate(definition, row)
    except SettingError:
        return definition.default


def get_int(key: str) -> int:
    return int(get_setting(key))


def get_dict(key: str) -> dict[str, Any]:
    """A dict setting merged over its declared default, so new fields get their default value."""
    default = dict(_definition(key).default or {})
    stored = get_setting(key)
    if isinstance(stored, dict):
        default.update(stored)
    return default


@transaction.atomic
def set_setting(key: str, value: Any, *, actor: Person | None, scope: str = "global") -> Any:
    """Validate and store a value, writing a before/after audit event."""
    definition = _definition(key)
    value = validate(definition, value)
    before = get_setting(key, scope)
    Setting.objects.update_or_create(key=key, scope=scope, defaults={"value": value, "updated_by": actor})
    if before != value:
        log_event(
            "setting.changed",
            actor=actor,
            object_type="setting",
            object_id=key,
            before={"value": before},
            after={"value": value},
        )
    return value


@transaction.atomic
def reset_setting(key: str, *, actor: Person | None, scope: str = "global") -> Any:
    """Return a setting to its default (the stored row is removed; this is configuration, not business data)."""
    definition = _definition(key)
    before = get_setting(key, scope)
    Setting.objects.filter(key=key, scope=scope).delete()
    if before != definition.default:
        log_event(
            "setting.reset",
            actor=actor,
            object_type="setting",
            object_id=key,
            before={"value": before},
            after={"value": definition.default},
        )
    return definition.default
