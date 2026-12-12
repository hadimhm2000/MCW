"""People import from the factory's HR data (section 4.1): file, REST API or one person by hand.

The app assumes NO column names: the admin maps the source columns to these fields.
Flow: parse -> map -> preview (ImportJob + ImportRow, nothing applied) -> apply in one transaction.
National IDs are encrypted as soon as they are read and never logged.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.activity import log_event
from core.crypto import decrypt, encrypt
from core.jalali import parse_user_date
from core.text import normalize_fa, search_key
from identity.models import (
    ImportJob,
    ImportRow,
    ImportRowAction,
    ImportSource,
    ImportStatus,
    LoginSession,
    Person,
    PersonStatus,
)
from org.models import PersonPosition, Position, PositionPath, Shift

HR_SOURCE = "hr"

# target field -> Persian label (also the headers of the blank Excel template)
FIELDS: dict[str, str] = {
    "employee_code": "کد پرسنلی",
    "first_name": "نام",
    "last_name": "نام خانوادگی",
    "phone": "شماره تماس",
    "national_id": "کد ملی",
    "unit": "واحد",
    "post_title": "عنوان پست",
    "shift": "شیفت",
    "hire_date": "تاریخ استخدام",
    "status": "وضعیت",
}
REQUIRED = ("employee_code", "first_name", "last_name")
_ACTIVE_WORDS = {"active", "1", "true", "yes", "فعال", "شاغل"}
_INACTIVE_WORDS = {
    "left",
    "inactive",
    "0",
    "false",
    "no",
    "غیرفعال",
    "ترک کار",
    "ترککار",
    "اخراج",
    "بازنشسته",
}


class HrImportError(ValueError):
    """Unreadable source. The message is safe to show (Persian)."""


# --- reading sources ----------------------------------------------------------------------


def read_table(name: str, content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """Headers and rows of a CSV or Excel file, all values as stripped strings."""
    if name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
        except Exception:
            raise HrImportError("فایل Excel خوانده نشد.") from None
        values = [
            ["" if c is None else str(c).strip() for c in row] for row in ws.iter_rows(values_only=True)
        ]
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HrImportError("فایل CSV باید با کدگذاری UTF-8 ذخیره شده باشد.") from None
        values = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]
    values = [row for row in values if any(row)]
    if not values:
        raise HrImportError("فایل خالی است.")
    headers = [h or f"ستون {i + 1}" for i, h in enumerate(values[0])]
    if len(set(headers)) != len(headers):
        raise HrImportError("نام ستون‌ها در فایل تکراری است.")
    rows = [dict(zip(headers, row + [""] * (len(headers) - len(row)), strict=False)) for row in values[1:]]
    return headers, rows


def guess_mapping(headers: list[str]) -> dict[str, str]:
    """Suggest a mapping when a header equals a field key or its Persian label."""
    normalized = {search_key(h): h for h in headers}
    mapping = {}
    for key, label in FIELDS.items():
        for candidate in (key, label, key.replace("_", "")):
            if search_key(candidate) in normalized:
                mapping[key] = normalized[search_key(candidate)]
                break
    if "employee_code" not in mapping and search_key("personnel_code") in normalized:
        mapping["employee_code"] = normalized[search_key("personnel_code")]
    return mapping


def blank_template_xlsx() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None  # noqa: S101
    ws.title = "people"
    ws.sheet_view.rightToLeft = True
    ws.append(list(FIELDS.values()))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# --- cleaning one record -----------------------------------------------------------------------


def _digits(value: str) -> str:
    return normalize_fa(value).replace(" ", "").replace("-", "")


def clean_phone(value: str) -> str:
    phone = _digits(value)
    if not phone:
        return ""
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    elif phone.startswith("0098"):
        phone = "0" + phone[4:]
    elif phone.startswith("98") and len(phone) == 12:
        phone = "0" + phone[2:]
    elif phone.startswith("9") and len(phone) == 10:
        phone = "0" + phone
    if not re.fullmatch(r"0\d{10}", phone):
        raise ValueError("شماره تماس نامعتبر است.")
    return phone


def clean_status(value: str) -> str:
    word = normalize_fa(value)
    if not word or word in _ACTIVE_WORDS:
        return PersonStatus.ACTIVE
    if word in _INACTIVE_WORDS or word.replace(" ", "") in _INACTIVE_WORDS:
        return PersonStatus.INACTIVE
    raise ValueError("وضعیت نامعتبر است (فعال یا ترک کار).")


@dataclass
class Record:
    employee_code: str
    first_name: str
    last_name: str
    phone: str
    national_id_enc: str  # Fernet token as text ("" = not given)
    unit: str
    post_title: str
    shift_id: int | None
    hire_date: date | None
    status: str


def clean_record(raw: dict[str, str], shifts: dict[str, int]) -> Record:
    """Validate one mapped record. Raises ValueError with a Persian message."""
    code = _digits(raw.get("employee_code", "")) if raw.get("employee_code") else ""
    code = code or ""
    if not code:
        raise ValueError("کد پرسنلی خالی است.")
    if len(code) > 40:
        raise ValueError("کد پرسنلی بیش از حد طولانی است.")
    first, last = (raw.get("first_name") or "").strip(), (raw.get("last_name") or "").strip()
    if not first or not last:
        raise ValueError("نام یا نام خانوادگی خالی است.")
    national = _digits(raw.get("national_id", ""))
    if national and not re.fullmatch(r"\d{10}", national):
        raise ValueError("کد ملی باید ۱۰ رقم باشد.")
    shift_name = search_key(raw.get("shift", ""))
    shift_id = None
    if shift_name:
        shift_id = shifts.get(shift_name) or next(
            (sid for name, sid in shifts.items() if shift_name in name), None
        )
        if shift_id is None:
            raise ValueError("شیفت در تنظیمات کارخانه پیدا نشد.")
    hire = None
    if (raw.get("hire_date") or "").strip():
        hire = parse_user_date(raw["hire_date"])
    return Record(
        employee_code=code,
        first_name=first[:100],
        last_name=last[:100],
        phone=clean_phone(raw.get("phone", "")),
        national_id_enc=encrypt(national).decode("ascii") if national else "",
        unit=(raw.get("unit") or "").strip(),
        post_title=(raw.get("post_title") or "").strip(),
        shift_id=shift_id,
        hire_date=hire,
        status=clean_status(raw.get("status", "")),
    )


def apply_mapping(row: dict[str, str], mapping: dict[str, str]) -> dict[str, str]:
    return {field: str(row.get(column, "") or "").strip() for field, column in mapping.items() if column}


# --- post matching ------------------------------------------------------------------------------


class PostMatcher:
    """Find a post by title; when several posts share a title, the unit column decides
    (it may name the post's unit or any upstream post/unit)."""

    def __init__(self) -> None:
        self.by_title: dict[str, list[Position]] = {}
        for p in Position.objects.filter(status="active", deleted_at__isnull=True).select_related("unit"):
            self.by_title.setdefault(search_key(p.title), []).append(p)
        self._context: dict[int, set[str]] = {}

    def _names_above(self, position: Position) -> set[str]:
        if position.pk not in self._context:
            ancestors = Position.objects.filter(
                pk__in=PositionPath.objects.filter(descendant=position).values("ancestor_id")
            ).select_related("unit")
            names = {search_key(a.title) for a in ancestors} | {search_key(a.unit.name) for a in ancestors}
            self._context[position.pk] = names
        return self._context[position.pk]

    def match(self, title: str, unit: str) -> Position | None:
        candidates = self.by_title.get(search_key(title), [])
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        key = search_key(unit)
        narrowed = [p for p in candidates if key and key in self._names_above(p)]
        return narrowed[0] if len(narrowed) == 1 else None


# --- preview --------------------------------------------------------------------------------------


def _current_post_id(person: Person) -> int | None:
    today = timezone.localdate()
    row = (
        PersonPosition.objects.filter(person=person, is_primary=True)
        .filter(Q(ends_on__isnull=True) | Q(ends_on__gte=today))
        .first()
    )
    return row.position_id if row else None


def _changes(person: Person, rec: Record, post: Position | None) -> dict[str, Any]:
    diff: dict[str, Any] = {}
    for f in ("first_name", "last_name", "phone", "shift_id", "hire_date", "status"):
        new = getattr(rec, f)
        if f == "phone" and not new:
            continue
        if f == "hire_date" and new is None:
            continue
        if getattr(person, f) != new:
            diff[f] = new.isoformat() if isinstance(new, date) else new
    if rec.national_id_enc and decrypt(person.national_id_enc) != decrypt(
        rec.national_id_enc.encode("ascii")
    ):
        diff["national_id"] = "***"
    if post is not None and _current_post_id(person) != post.pk:
        diff["post"] = post.pk
    return diff


@transaction.atomic
def build_preview(
    *,
    actor: Person | None,
    source: str,
    mapping: dict[str, str],
    rows: list[dict[str, str]],
    deactivate_missing: bool,
) -> ImportJob:
    """Create a preview job. Nothing outside import_jobs/import_rows is written."""
    job = ImportJob.objects.create(
        source=source, mapping=mapping, created_by=actor, deactivate_missing=deactivate_missing
    )
    shifts = {search_key(s.name): s.pk for s in Shift.objects.filter(status="active")}
    matcher = PostMatcher()
    seen: set[str] = set()
    existing = {p.employee_code: p for p in Person.objects.all()}
    counts = {a.value: 0 for a in ImportRowAction}
    no_post: list[str] = []
    rows_out = []
    for number, row in enumerate(rows, start=2):
        mapped = apply_mapping(row, mapping)
        try:
            rec = clean_record(mapped, shifts)
        except ValueError as exc:
            safe = {k: v for k, v in mapped.items() if k != "national_id"}
            rows_out.append(
                ImportRow(job=job, row_number=number, raw=safe, action="error", error_text=str(exc))
            )
            counts["error"] += 1
            continue
        raw: dict[str, Any] = {
            "employee_code": rec.employee_code,
            "first_name": rec.first_name,
            "last_name": rec.last_name,
            "phone": rec.phone,
            "national_id_enc": rec.national_id_enc,
            "unit": rec.unit,
            "post_title": rec.post_title,
            "shift_id": rec.shift_id,
            "hire_date": rec.hire_date.isoformat() if rec.hire_date else None,
            "status": rec.status,
        }
        if rec.employee_code in seen:
            rows_out.append(
                ImportRow(
                    job=job,
                    row_number=number,
                    raw=raw,
                    action="duplicate",
                    error_text="کد پرسنلی در همین فایل تکراری است.",
                )
            )
            counts["duplicate"] += 1
            continue
        seen.add(rec.employee_code)
        post = matcher.match(rec.post_title, rec.unit) if rec.post_title else None
        raw["post_id"] = post.pk if post else None
        if post is None and rec.status == PersonStatus.ACTIVE:
            no_post.append(rec.employee_code)
        person = existing.get(rec.employee_code)
        if person is None:
            action = "create"
        else:
            diff = _changes(person, rec, post)
            raw["changes"] = sorted(diff)
            action = "update" if diff else "skip"
        rows_out.append(ImportRow(job=job, row_number=number, raw=raw, action=action))
        counts[action] += 1
    ImportRow.objects.bulk_create(rows_out)
    missing: list[str] = []
    if deactivate_missing:
        missing = list(
            Person.objects.filter(external_source=HR_SOURCE, status=PersonStatus.ACTIVE)
            .exclude(employee_code__in=seen)
            .values_list("employee_code", flat=True)
        )
    job.stats = {**counts, "no_post": no_post, "missing": missing, "total": len(rows)}
    job.save(update_fields=["stats", "updated_at"])
    log_event(
        "hr.import_previewed",
        actor=actor,
        obj=job,
        after=dict(counts) | {"source": source},
    )
    return job


# --- apply ------------------------------------------------------------------------------------------


def _end_sessions(person: Person) -> None:
    LoginSession.objects.filter(person=person, ended_at__isnull=True).update(
        ended_at=timezone.now(), end_reason="deactivated"
    )


@transaction.atomic
def apply_job(*, actor: Person | None, job: ImportJob) -> dict[str, Any]:
    job = ImportJob.objects.select_for_update().get(pk=job.pk)
    if job.status != ImportStatus.PREVIEW:
        raise HrImportError("این پیش‌نمایش قبلاً اعمال یا لغو شده است.")
    result = {"created": 0, "updated": 0, "deactivated": 0, "failed": 0}
    today = timezone.localdate()
    for row in job.rows.filter(action__in=("create", "update")):
        raw = row.raw
        person = Person.objects.filter(employee_code=raw["employee_code"]).first()
        values = {
            "first_name": raw["first_name"],
            "last_name": raw["last_name"],
            "shift_id": raw["shift_id"],
            "status": raw["status"],
            "external_source": HR_SOURCE,
        }
        if raw["phone"]:
            values["phone"] = raw["phone"]
        if raw["hire_date"]:
            values["hire_date"] = date.fromisoformat(raw["hire_date"])
        if person is None:
            person = Person(employee_code=raw["employee_code"], **values)
            if raw["national_id_enc"]:
                person.national_id_enc = raw["national_id_enc"].encode("ascii")
            person.save()
            result["created"] += 1
            log_event(
                "person.created",
                actor=actor,
                obj=person,
                after={"employee_code": person.employee_code, "source": job.source},
            )
        else:
            before = {
                f: getattr(person, f) for f in ("first_name", "last_name", "phone", "status", "shift_id")
            }
            for key, value in values.items():
                setattr(person, key, value)
            if raw["national_id_enc"]:
                person.national_id_enc = raw["national_id_enc"].encode("ascii")
            person.save()
            after = {f: getattr(person, f) for f in before}
            result["updated"] += 1
            log_event(
                "person.updated",
                actor=actor,
                obj=person,
                before=before,
                after=after | {"fields": raw.get("changes", [])},
            )
            if person.status != PersonStatus.ACTIVE:
                _end_sessions(person)
        post_id = raw.get("post_id")
        if post_id and _current_post_id(person) != post_id:
            PersonPosition.objects.filter(person=person, is_primary=True, ends_on__isnull=True).update(
                ends_on=today - timedelta(days=1)
            )
            PersonPosition.objects.create(person=person, position_id=post_id, is_primary=True)
            log_event(
                "person.position_assigned",
                actor=actor,
                obj=person,
                after={"position": post_id, "source": "import"},
            )
    result["failed"] = job.rows.filter(action__in=("error", "duplicate")).count()
    for code in job.stats.get("missing", []):
        person = Person.objects.filter(employee_code=code, status=PersonStatus.ACTIVE).first()
        if person is None:
            continue
        person.status = PersonStatus.INACTIVE
        person.save(update_fields=["status", "search_text", "updated_at"])
        _end_sessions(person)
        result["deactivated"] += 1
        log_event(
            "person.deactivated",
            actor=actor,
            obj=person,
            before={"status": "active"},
            after={"status": "inactive", "reason": "missing_from_hr"},
        )
    job.status = ImportStatus.APPLIED
    job.applied_at = timezone.now()
    job.stats = {**job.stats, "result": result}
    job.save(update_fields=["status", "applied_at", "stats", "updated_at"])
    log_event("hr.import_applied", actor=actor, obj=job, after=result | {"source": job.source})
    return result


@transaction.atomic
def cancel_job(*, actor: Person | None, job: ImportJob) -> None:
    if job.status == ImportStatus.PREVIEW:
        job.status = ImportStatus.CANCELLED
        job.save(update_fields=["status", "updated_at"])
        log_event("hr.import_cancelled", actor=actor, obj=job)


def people_without_post() -> list[Person]:
    today = timezone.localdate()
    with_post = PersonPosition.objects.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=today)).values(
        "person_id"
    )
    return list(
        Person.objects.filter(status=PersonStatus.ACTIVE).exclude(pk__in=with_post).order_by("last_name")
    )


# --- manual add --------------------------------------------------------------------------------------


@transaction.atomic
def add_person(*, actor: Person | None, data: dict[str, str], post: Position | None) -> Person:
    """Add one person by hand (same cleaning rules as the file import)."""
    shifts = {search_key(s.name): s.pk for s in Shift.objects.filter(status="active")}
    rec = clean_record(data, shifts)
    if Person.objects.filter(employee_code=rec.employee_code).exists():
        raise ValueError("این کد پرسنلی قبلاً ثبت شده است.")
    person = Person(
        employee_code=rec.employee_code,
        first_name=rec.first_name,
        last_name=rec.last_name,
        phone=rec.phone,
        shift_id=rec.shift_id,
        hire_date=rec.hire_date,
        status=rec.status,
    )
    if rec.national_id_enc:
        person.national_id_enc = rec.national_id_enc.encode("ascii")
    person.save()
    job = ImportJob.objects.create(
        source=ImportSource.MANUAL,
        created_by=actor,
        status=ImportStatus.APPLIED,
        applied_at=timezone.now(),
        stats={"created": 1},
    )
    log_event(
        "person.created",
        actor=actor,
        obj=person,
        after={"employee_code": person.employee_code, "source": "manual", "job": job.pk},
    )
    if post is not None:
        PersonPosition.objects.create(person=person, position=post, is_primary=True)
        log_event("person.position_assigned", actor=actor, obj=person, after={"position": post.pk})
    return person
