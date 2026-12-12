"""Letterheads (map 11.6): admin data. Several letterheads (units, affiliated companies), one default."""

from __future__ import annotations

import base64
from typing import Any

from django.core.files.storage import default_storage
from django.db import transaction

from core.activity import log_event, snapshot
from core.files import store_upload
from core.models import FileKind, StoredFile
from forms.library import FormError
from forms.models import Letterhead
from identity.models import Person
from org.access import can

FIELD_KEYS = ("company", "address", "phone", "fax", "website", "footer")
FIELD_LABELS = {
    "company": "نام کارخانه یا شرکت",
    "address": "نشانی",
    "phone": "تلفن",
    "fax": "دورنگار",
    "website": "وب‌سایت",
    "footer": "متن پاورقی",
}
NO_LETTERHEAD = "هنوز سربرگی تعریف نشده است. ادمین باید ابتدا یک سربرگ بسازد."


def _need_manage(actor: Person | None) -> None:
    if actor is not None and not can(actor, "letterhead.manage"):
        raise FormError("مدیریت سربرگ فقط برای ادمین است.")


def clean_fields(raw: dict[str, Any]) -> dict[str, str]:
    return {k: str(raw.get(k, "") or "").strip()[:300] for k in FIELD_KEYS}


def save(
    actor: Person | None,
    *,
    letterhead: Letterhead | None = None,
    name: str,
    fields: dict[str, Any],
    unit_id: int | None = None,
    logo: bytes | None = None,
    logo_name: str = "",
    is_default: bool = False,
) -> Letterhead:
    _need_manage(actor)
    name = name.strip()[:120]
    if not name:
        raise FormError("نام سربرگ را بنویسید.")
    with transaction.atomic():
        lh = letterhead or Letterhead()
        before = snapshot(lh, ["name", "unit_id", "fields", "is_default", "logo_file_id"]) if lh.pk else None
        lh.name, lh.unit_id, lh.fields = name, unit_id, clean_fields(fields)
        if logo:
            lh.logo_file = store_upload(
                owner=actor, data=logo, kind=FileKind.LOGO, purpose="logo", original_name=logo_name
            )
        if (
            is_default
            or not Letterhead.objects.filter(active=True, is_default=True).exclude(pk=lh.pk).exists()
        ):
            Letterhead.objects.filter(active=True, is_default=True).exclude(pk=lh.pk).update(is_default=False)
            lh.is_default = True
        lh.save()
        log_event(
            "letterhead.saved",
            actor=actor,
            obj=lh,
            before=before,
            after=snapshot(lh, ["name", "unit_id", "fields", "is_default", "logo_file_id"]),
        )
    return lh


def deactivate(actor: Person, lh: Letterhead) -> None:
    _need_manage(actor)
    with transaction.atomic():
        lh.active, was_default, lh.is_default = False, lh.is_default, False
        lh.save(update_fields=["active", "is_default", "updated_at"])
        if was_default:
            other = Letterhead.objects.filter(active=True).order_by("id").first()
            if other is not None:
                other.is_default = True
                other.save(update_fields=["is_default", "updated_at"])
        log_event("letterhead.deactivated", actor=actor, obj=lh, after={"active": False})


def for_unit(unit_id: int | None) -> Letterhead | None:
    """The letterhead of a unit (or its parents), else the default one."""
    from org.models import Unit

    seen: set[int] = set()
    while unit_id and unit_id not in seen:
        seen.add(unit_id)
        found = Letterhead.objects.filter(active=True, unit_id=unit_id).order_by("-is_default", "id").first()
        if found is not None:
            return found
        unit_id = Unit.objects.filter(pk=unit_id).values_list("parent_id", flat=True).first()
    return Letterhead.objects.filter(active=True, is_default=True).first()


def logo_data_uri(lh: Letterhead) -> str:
    record: StoredFile | None = lh.logo_file
    if record is None or record.deleted_at is not None:
        return ""
    with default_storage.open(record.storage_path, "rb") as fh:
        data = fh.read()
    return f"data:{record.mime};base64,{base64.b64encode(data).decode()}"


# --- configuration export/import (core.configio extra section) ------------------------------------


def export_section() -> list[dict[str, Any]]:
    from org.models import Unit

    names = dict(Unit.objects.values_list("id", "name"))
    return [
        {
            "name": lh.name,
            "unit_name": names.get(lh.unit_id, "") if lh.unit_id else "",
            "fields": lh.fields,
            "is_default": lh.is_default,
            "logo": logo_data_uri(lh),
        }
        for lh in Letterhead.objects.filter(active=True).select_related("logo_file").order_by("id")
    ]


def validate_section(items: list[Any], errors: list[str]) -> None:
    for item in items:
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            errors.append("سربرگ بدون نام.")
        elif item.get("logo") and not str(item["logo"]).startswith("data:image/"):
            errors.append(f"لوگوی سربرگ «{item['name']}» معتبر نیست.")


def run_section(items: list[Any], plan: Any, *, actor: Person | None, apply: bool) -> None:
    from org.models import Unit

    for item in items:
        name = str(item["name"]).strip()
        if Letterhead.objects.filter(active=True, name=name).exists():
            plan.existing.append(f"سربرگ: {name}")
            continue
        plan.create.append(f"سربرگ: {name}")
        if not apply:
            continue
        unit = (
            Unit.objects.filter(name=item.get("unit_name") or "-").first() if item.get("unit_name") else None
        )
        logo = None
        if item.get("logo"):
            logo = base64.b64decode(str(item["logo"]).partition(",")[2])
        save(
            actor,
            name=name,
            fields=dict(item.get("fields") or {}),
            unit_id=unit.pk if unit else None,
            logo=logo,
            logo_name="logo",
            is_default=bool(item.get("is_default")),
        )
