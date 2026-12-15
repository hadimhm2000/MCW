"""Letterheads (map 11.6): admin data. Several letterheads (units, affiliated companies), one default."""

from __future__ import annotations

import base64
import json
import os
import subprocess  # nosec: fixed argument list, our own script
import sys
import tempfile
from pathlib import Path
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
DESIGN_HELP = "طرح سربرگ باید عکس (PNG یا JPG)، PDF یا فایل لایه‌باز فتوشاپ (PSD) باشد."
WORKER = Path(__file__).resolve().parent / "letterhead_worker.py"
MAX_DESIGN_BYTES = 30 * 1024 * 1024
# where the text starts and ends on a page with a full design (mm); editable per letterhead
DEFAULT_TOP_MM, DEFAULT_BOTTOM_MM = 45, 30


def design_png(data: bytes) -> tuple[bytes, int, int]:
    """Turn an uploaded design (image, PDF, AI with PDF inside, PSD) into one PNG page, in a sandbox."""
    if not data:
        raise FormError(DESIGN_HELP)
    if len(data) > MAX_DESIGN_BYTES:
        raise FormError("حجم فایل طرح سربرگ بیشتر از ۳۰ مگابایت است.")
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "design.bin", Path(tmp) / "out"
        src.write_bytes(data)
        out.mkdir()
        try:
            subprocess.run(  # noqa: S603
                [sys.executable, "-I", str(WORKER), str(src), str(out)],
                cwd=tmp,
                env={k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ},
                timeout=60,
                capture_output=True,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise FormError("خواندن طرح سربرگ بیش از حد طول کشید.") from None
        result_file = out / "result.json"
        result = json.loads(result_file.read_text(encoding="utf-8")) if result_file.exists() else {}
        if not result.get("ok"):
            raise FormError(DESIGN_HELP)
        return (out / "page.png").read_bytes(), int(result["width"]), int(result["height"])


def _margins(raw: dict[str, Any], size: tuple[int, int] | None, old: dict[str, Any]) -> dict[str, Any]:
    """top_mm/bottom_mm typed by the admin, else (new design) guessed from its shape, else kept."""

    def num(key: str) -> int | None:
        text = str(raw.get(key, "") or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        return max(0, min(150, int(text))) if text.isdigit() else None

    top, bottom = num("top_mm"), num("bottom_mm")
    if size is not None and top is None:
        width, height = size
        page_like = height / width > 1.2
        # a wide strip is only a header: the text starts right below it
        top = DEFAULT_TOP_MM if page_like else round(210 * height / width) + 8
        bottom = bottom if bottom is not None else (DEFAULT_BOTTOM_MM if page_like else 18)
    full = (size[1] / size[0] > 1.2) if size is not None else bool(old.get("design_full", True))
    return {
        "design_full": full,  # a whole A4 page (stretched to the page) or only a header strip (on top)
        "top_mm": top if top is not None else int(old.get("top_mm", DEFAULT_TOP_MM)),
        "bottom_mm": bottom if bottom is not None else int(old.get("bottom_mm", DEFAULT_BOTTOM_MM)),
    }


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
    design: bytes | None = None,
    design_name: str = "",
    remove_design: bool = False,
) -> Letterhead:
    _need_manage(actor)
    name = name.strip()[:120]
    if not name:
        raise FormError("نام سربرگ را بنویسید.")
    png = design_png(design) if design else None  # outside the transaction: it may take seconds
    keys = ["name", "unit_id", "fields", "is_default", "logo_file_id", "background_file_id"]
    with transaction.atomic():
        lh = letterhead or Letterhead()
        before = snapshot(lh, keys) if lh.pk else None
        old = dict(lh.fields or {})
        lh.name, lh.unit_id, lh.fields = name, unit_id, clean_fields(fields)
        if png is not None:
            lh.background_file = store_upload(
                owner=actor, data=png[0], kind=FileKind.LOGO, purpose="letterhead", original_name=design_name
            )
        elif remove_design:
            lh.background_file = None
        if lh.background_file_id:
            lh.fields.update(_margins(fields, png[1:] if png else None, old))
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
        log_event("letterhead.saved", actor=actor, obj=lh, before=before, after=snapshot(lh, keys))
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


def design_data_uri(lh: Letterhead) -> str:
    return _data_uri(lh.background_file)


def logo_data_uri(lh: Letterhead) -> str:
    return _data_uri(lh.logo_file)


def _data_uri(record: StoredFile | None) -> str:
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
