"""Form builder services (map 11.3): schema validation, draft versions and publishing.

Versions are append-only. A form has at most one unpublished draft row; saving edits that row.
Publishing freezes the draft (a DB trigger refuses any later UPDATE or DELETE of a published row) and
makes it the form's current version. Editing a published form opens a new draft (version_no + 1),
so submissions made on an older version always render with the schema they were filled in.

Schema (jsonb):
    {"steps": [{"title": str, "fields": [field, ...]}, ...]}     one step = one page
    field = {"key", "type", "label", "required", "help"?, "unit"?, "options"?, "columns"?,
             "show_if"?: {"field": key, "value": str},
             "min_today"?: true                      (date: only today or later can be picked)
             "days_between"?: [from_key, to_key]}    (number: day count of two earlier date fields)
"""

from __future__ import annotations

import re
from typing import Any

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from core.activity import log_event
from core.rls import system_context
from forms.library import FormError, _need_builder, refresh_search
from forms.models import Form, FormFlow, FormStatus, FormVersion
from identity.models import Person

FIELD_TYPES: dict[str, str] = {
    "text": "متن",
    "number": "عدد با واحد",
    "date": "تاریخ شمسی",
    "time": "ساعت",
    "choice": "انتخاب (یکی)",
    "multichoice": "انتخاب (چندتا)",
    "checkbox": "تیک",
    "table": "جدول",
    "photo": "عکس",
    "video": "ویدیوی کوتاه",
    "voice": "صدا",
    "signature": "امضا",
    "person": "انتخاب فرد",
    "file": "فایل پیوست",
}
CONDITION_SOURCES = {"choice", "multichoice", "checkbox"}
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_STEPS = 20
MAX_FIELDS = 200
MAX_OPTIONS = 50
MAX_COLUMNS = 12

EMPTY_SCHEMA: dict[str, Any] = {"steps": [{"title": "مرحله ۱", "fields": []}]}


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _clean_field(raw: Any, n: int, seen: dict[str, str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FormError("ساختار فیلد نامعتبر است.")
    ftype = raw.get("type")
    if ftype not in FIELD_TYPES:
        raise FormError("نوع فیلد نامعتبر است.")
    label = _text(raw.get("label"), 200)
    if not label:
        raise FormError(f"فیلد شماره {n} عنوان ندارد.")
    key = str(raw.get("key") or f"f{n}").strip().lower()
    if not KEY_RE.match(key):
        key = f"f{n}"
    while key in seen:
        key = f"{key}_{n}"[:40]
    field: dict[str, Any] = {"key": key, "type": ftype, "label": label, "required": bool(raw.get("required"))}
    if _text(raw.get("help"), 300):
        field["help"] = _text(raw.get("help"), 300)
    if ftype == "number" and _text(raw.get("unit"), 30):
        field["unit"] = _text(raw.get("unit"), 30)
    if ftype == "date" and raw.get("min_today"):
        field["min_today"] = True
    between = raw.get("days_between")
    if ftype == "number" and isinstance(between, list | tuple) and any(between):
        keys = [str(k or "") for k in between][:2]
        if len(keys) != 2 or any(seen.get(k) != "date" for k in keys) or keys[0] == keys[1]:
            raise FormError(f"برای محاسبه خودکار «{label}» دو فیلد تاریخ پیش از آن را انتخاب کنید.")
        field["days_between"] = keys
    if ftype in ("choice", "multichoice"):
        options = [_text(o, 100) for o in (raw.get("options") or [])]
        options = list(dict.fromkeys(o for o in options if o))
        if not options:
            raise FormError(f"برای «{label}» دست‌کم یک گزینه بنویسید.")
        if len(options) > MAX_OPTIONS:
            raise FormError(f"«{label}» بیش از {MAX_OPTIONS} گزینه دارد.")
        field["options"] = options
    if ftype == "table":
        columns = [c for c in (_text(c, 100) for c in (raw.get("columns") or [])) if c]
        if not columns:
            raise FormError(f"برای جدول «{label}» دست‌کم یک ستون بنویسید.")
        field["columns"] = columns[:MAX_COLUMNS]
    cond = raw.get("show_if")
    if isinstance(cond, dict) and cond.get("field"):
        source = str(cond["field"])
        if source not in seen:
            raise FormError(f"شرط نمایش «{label}» باید به فیلدی پیش از آن اشاره کند.")
        if seen[source] not in CONDITION_SOURCES:
            raise FormError(f"شرط نمایش «{label}» فقط روی فیلد انتخابی یا تیک ممکن است.")
        field["show_if"] = {"field": source, "value": _text(cond.get("value"), 100)}
    seen[key] = ftype
    return field


def validate_schema(raw: Any) -> dict[str, Any]:
    """Return a cleaned schema or raise FormError with the first problem, in Persian."""
    if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list) or not raw["steps"]:
        raise FormError("فرم دست‌کم یک مرحله لازم دارد.")
    if len(raw["steps"]) > MAX_STEPS:
        raise FormError(f"فرم حداکثر {MAX_STEPS} مرحله می‌تواند داشته باشد.")
    seen: dict[str, str] = {}
    steps = []
    n = 0
    for i, step in enumerate(raw["steps"], start=1):
        if not isinstance(step, dict) or not isinstance(step.get("fields", []), list):
            raise FormError("ساختار مرحله نامعتبر است.")
        fields = []
        for raw_field in step.get("fields", []):
            n += 1
            if n > MAX_FIELDS:
                raise FormError(f"فرم حداکثر {MAX_FIELDS} فیلد می‌تواند داشته باشد.")
            fields.append(_clean_field(raw_field, n, seen))
        steps.append({"title": _text(step.get("title"), 120) or f"مرحله {i}", "fields": fields})
    return {"steps": steps}


def field_count(schema: dict[str, Any]) -> int:
    return sum(len(s.get("fields", [])) for s in schema.get("steps", []))


def draft_of(form: Form) -> FormVersion | None:
    return form.versions.filter(published_at__isnull=True).order_by("-version_no").first()


def working_schema(form: Form) -> dict[str, Any]:
    """What the builder shows: the open draft, else the current published version, else empty."""
    draft = draft_of(form)
    if draft is not None:
        return dict(draft.schema)
    if form.current_version is not None:
        return dict(form.current_version.schema)
    return dict(EMPTY_SCHEMA)


def _next_no(form: Form) -> int:
    return int(form.versions.aggregate(m=Max("version_no"))["m"] or 0) + 1


def create_form(actor: Person, title: str, *, category_id: int | None = None) -> Form:
    _need_builder(actor)
    title = title.strip()[:200]
    if not title:
        raise FormError("عنوان فرم را بنویسید.")
    with transaction.atomic():
        form = Form(title=title, category_id=category_id, status=FormStatus.DRAFT, created_by=actor)
        refresh_search(form)
        form.save()
        FormFlow.objects.create(form=form)
        FormVersion.objects.create(form=form, version_no=1, schema=EMPTY_SCHEMA)
        log_event("form.created", actor=actor, obj=form, after={"title": title})
    return form


def save_draft(actor: Person, form: Form, raw_schema: Any) -> FormVersion:
    """Validate and store the builder's schema in the open draft (opening a new one if needed)."""
    _need_builder(actor)
    schema = validate_schema(raw_schema)
    with transaction.atomic():
        form = Form.objects.select_for_update().get(pk=form.pk)
        draft = draft_of(form)
        created = draft is None
        if draft is None:
            draft = FormVersion(form=form, version_no=_next_no(form))
        draft.schema = schema
        draft.edited_at = timezone.now()
        draft.edited_by = actor
        draft.save()
        log_event(
            "form.draft.saved",
            actor=actor,
            obj=form,
            after={"version_no": draft.version_no, "fields": field_count(schema), "new": created},
        )
    return draft


def can_publish(form: Form, draft: FormVersion | None, reviewed: bool) -> str | None:
    """None when publishing is allowed, else the Persian reason."""
    if draft is None:
        return "پیش‌نویسی برای انتشار وجود ندارد."
    if field_count(draft.schema) == 0:
        return "فرم بدون فیلد منتشر نمی‌شود."
    if form.needs_review or draft.from_import:
        if draft.edited_at is None:
            return "این پیش‌نویس از روی PDF یا عکس ساخته شده؛ پیش از انتشار باید آن را ویرایش و ذخیره کنید."
        if not reviewed:
            return "تأیید کنید که پیش‌نویس را با فرم اصلی مقایسه و اصلاح کرده‌اید."
    return None


def publish(actor: Person, form: Form, *, reviewed: bool = False) -> FormVersion:
    _need_builder(actor)
    with transaction.atomic():
        form = Form.objects.select_for_update().get(pk=form.pk)
        draft = draft_of(form)
        reason = can_publish(form, draft, reviewed)
        if reason or draft is None:
            raise FormError(reason or "پیش‌نویسی برای انتشار وجود ندارد.")
        validate_schema(draft.schema)
        draft.published_at = timezone.now()
        draft.published_by = actor
        draft.save(update_fields=["published_at", "published_by"])
        before = {"status": form.status, "version": form.current_version_id}
        form.current_version = draft
        form.status = FormStatus.PUBLISHED
        form.needs_review = False
        form.save(update_fields=["current_version", "status", "needs_review", "updated_at"])
        log_event(
            "form.published",
            actor=actor,
            obj=form,
            before=before,
            after={"status": form.status, "version_no": draft.version_no, "reviewed": reviewed},
        )
    return draft


def versions(form: Form) -> list[FormVersion]:
    return list(form.versions.select_related("published_by").order_by("-version_no"))


def _condition_met(cond: dict[str, Any], data: dict[str, Any]) -> bool:
    value = data.get(cond["field"])
    if isinstance(value, list):
        return bool(cond["value"] in value)
    if value is True:
        value = "1"
    return str(value if value is not None else "") == str(cond["value"])


def render_rows(
    schema: dict[str, Any], data: dict[str, Any], *, preview: bool = False
) -> list[dict[str, Any]]:
    """Read-only rows of a filled form, rendered with the schema of ITS version (old ones too).
    preview=True shows every field (with its condition) for the admin's version page."""
    rows: list[dict[str, Any]] = []
    for step in schema.get("steps", []):
        rows.append({"step": step.get("title", "")})
        for field in step.get("fields", []):
            cond = field.get("show_if")
            if cond and not preview and not _condition_met(cond, data):
                continue
            value = data.get(field["key"])
            if field["type"] == "checkbox":
                shown: Any = "بله" if value in (True, "1", "on", "true") else "خیر"
            elif field["type"] == "multichoice" and isinstance(value, list):
                shown = "، ".join(str(v) for v in value)
            elif field["type"] == "table" and isinstance(value, list):
                shown = value
            elif value in (None, ""):
                shown = "—"
            elif field["type"] in MEDIA_TYPES and str(value).isdigit():
                shown = "پیوست"
            elif field["type"] == "person" and str(value).isdigit():
                shown = _person_names([int(value)]).get(int(value), "—")
            else:
                if field["type"] == "number" and isinstance(value, float) and value.is_integer():
                    value = int(value)  # «۲ روز», not «2.0 روز»
                shown = f"{value} {field.get('unit', '')}".strip()
            row = {"field": field, "value": shown, "type_label": FIELD_TYPES.get(field["type"], "")}
            if field["type"] in MEDIA_TYPES and not preview and str(value or "").isdigit():
                row["file_id"] = int(str(value))  # shown as a picture / player / link, not as its number
            rows.append(row)
    return rows


MEDIA_TYPES = {"photo", "video", "voice", "signature", "file"}


def _person_names(ids: list[int]) -> dict[int, str]:
    """Names of picked people. Persons RLS may hide them from the reader, so read as the system
    (a name only, like the chat directory)."""
    with system_context():
        return {p.pk: p.full_name for p in Person.objects.filter(pk__in=ids)}
