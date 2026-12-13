"""People pages (step 1.10): HR import, manual add, HR API, bulk assignment, profile and search."""

from __future__ import annotations

import base64
from typing import Any

from django import forms
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.activity import log_event
from core.config import get_int
from core.crypto import decrypt, encrypt
from core.files import FileRejectedError, store_upload
from core.permissions import require_login, require_permission
from core.rls import system_context
from identity import bulk, hr_api, hr_import
from identity.hr_import import FIELDS, REQUIRED
from identity.models import (
    BulkKind,
    BulkOperation,
    HrApiSource,
    ImportJob,
    ImportMappingProfile,
    ImportSource,
    Person,
    PhoneVisibility,
)
from identity.people import profile_card, search_people
from identity.security import require_second_factor
from org.access import can
from org.models import Position, Shift, Unit

UPLOAD_KEY = "kh_hr_upload"
BULK_KEY = "kh_bulk_preview"


# --- HR import: file -----------------------------------------------------------------------------


@require_permission("people.import")
@require_second_factor
def people_import(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "فایل را انتخاب کنید.")
            return redirect("people_import")
        content = upload.read()
        try:
            _headers, rows = hr_import.read_table(upload.name or "", content)
        except hr_import.HrImportError as exc:
            messages.error(request, str(exc))
            return redirect("people_import")
        # Keep the file only encrypted (it may hold national IDs) until the preview is built.
        request.session[UPLOAD_KEY] = {
            "name": upload.name,
            "data": encrypt(base64.b64encode(content).decode("ascii")).decode("ascii"),
            "rows": len(rows),
        }
        return redirect("people_import_map")
    with system_context():
        jobs = list(ImportJob.objects.order_by("-id")[:10])
        without_post = hr_import.people_without_post()[:50]
    return render(
        request,
        "people/import.html",
        {
            "jobs": jobs,
            "without_post": without_post,
            "sources": HrApiSource.objects.order_by("name"),
            "perms_people_manage": can(request.person, "people.manage"),  # type: ignore[attr-defined]
            "nav": "home",
        },
    )


def _uploaded(request: HttpRequest) -> tuple[list[str], list[dict[str, str]]] | None:
    stored = request.session.get(UPLOAD_KEY)
    if not stored:
        return None
    raw = decrypt(stored["data"].encode("ascii"))
    if raw is None:
        return None
    return hr_import.read_table(stored["name"], base64.b64decode(raw))


class MappingForm(forms.Form):
    deactivate_missing = forms.BooleanField(
        label="افرادی که در این فایل نیستند غیرفعال شوند (فقط افرادی که قبلاً از منابع انسانی آمده‌اند)",
        required=False,
    )
    profile_name = forms.CharField(label="ذخیره این نگاشت با نام (اختیاری)", required=False, max_length=100)

    def __init__(self, *args: Any, headers: list[str], initial_map: dict[str, str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [("", "— ندارد —")] + [(h, h) for h in headers]
        for key, label in FIELDS.items():
            self.fields[f"map_{key}"] = forms.ChoiceField(
                label=label + (" *" if key in REQUIRED else ""),
                choices=choices,
                required=key in REQUIRED,
                initial=initial_map.get(key, ""),
            )
        self.order_fields([f"map_{k}" for k in FIELDS] + ["deactivate_missing", "profile_name"])

    def mapping(self) -> dict[str, str]:
        return {k: self.cleaned_data[f"map_{k}"] for k in FIELDS if self.cleaned_data.get(f"map_{k}")}


@require_permission("people.import")
@require_second_factor
def people_import_map(request: HttpRequest) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    table = _uploaded(request)
    if table is None:
        messages.error(request, "فایل را دوباره انتخاب کنید.")
        return redirect("people_import")
    headers, rows = table
    profiles = list(ImportMappingProfile.objects.order_by("name"))
    initial = hr_import.guess_mapping(headers)
    chosen = request.GET.get("profile")
    if chosen and chosen.isdigit():
        profile = next((p for p in profiles if p.pk == int(chosen)), None)
        if profile is not None:
            initial = {k: v for k, v in profile.mapping.items() if v in headers}
    form = MappingForm(request.POST or None, headers=headers, initial_map=initial)
    if request.method == "POST" and form.is_valid():
        mapping = form.mapping()
        name = form.cleaned_data["profile_name"].strip()
        with system_context():
            if name:
                ImportMappingProfile.objects.update_or_create(
                    name=name, defaults={"mapping": mapping, "created_by": actor}
                )
                log_event(
                    "hr.mapping_saved",
                    actor=actor,
                    object_type="import_mapping",
                    object_id=name,
                    after=mapping,
                )
            job = hr_import.build_preview(
                actor=actor,
                source=ImportSource.FILE,
                mapping=mapping,
                rows=rows,
                deactivate_missing=form.cleaned_data["deactivate_missing"],
            )
        request.session.pop(UPLOAD_KEY, None)
        return redirect("people_import_preview", job_id=job.pk)
    sample = [{h: r.get(h, "") for h in headers} for r in rows[:3]]
    return render(
        request,
        "people/import_map.html",
        {
            "form": form,
            "headers": headers,
            "sample": sample,
            "profiles": profiles,
            "rows": len(rows),
            "nav": "home",
        },
    )


@require_permission("people.import")
@require_second_factor
def people_import_preview(request: HttpRequest, job_id: int) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    with system_context():
        job = get_object_or_404(ImportJob, pk=job_id)
        if request.method == "POST":
            try:
                if request.POST.get("action") == "cancel":
                    hr_import.cancel_job(actor=actor, job=job)
                    messages.success(request, "پیش‌نمایش لغو شد؛ چیزی تغییر نکرد.")
                    return redirect("people_import")
                result = hr_import.apply_job(actor=actor, job=job)
            except hr_import.HrImportError as exc:
                messages.error(request, str(exc))
                return redirect("people_import_preview", job_id=job.pk)
            messages.success(
                request,
                f"{result['created']} نفر اضافه، {result['updated']} نفر به‌روز و {result['deactivated']} نفر غیرفعال شد. "
                f"{result['failed']} ردیف ناموفق بود.",
            )
            return redirect("people_import_preview", job_id=job.pk)
        problem_rows = list(job.rows.filter(action__in=("error", "duplicate"))[:200])
        no_post = job.stats.get("no_post", [])
    return render(
        request,
        "people/import_preview.html",
        {"job": job, "stats": job.stats, "problem_rows": problem_rows, "no_post": no_post, "nav": "home"},
    )


@require_permission("people.import")
def people_import_template(request: HttpRequest) -> HttpResponse:
    response = HttpResponse(
        hr_import.blank_template_xlsx(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="people-template.xlsx"'
    return response


# --- manual add -------------------------------------------------------------------------------------


class PersonForm(forms.Form):
    employee_code = forms.CharField(label="کد پرسنلی", max_length=40)
    first_name = forms.CharField(label="نام", max_length=100)
    last_name = forms.CharField(label="نام خانوادگی", max_length=100)
    phone = forms.CharField(label="شماره تماس", max_length=20, required=False)
    national_id = forms.CharField(label="کد ملی (اختیاری)", max_length=20, required=False)
    post = forms.TypedChoiceField(label="پست", coerce=int, required=False, empty_value=None)
    shift = forms.CharField(label="شیفت", required=False)
    hire_date = forms.CharField(label="تاریخ استخدام", required=False, help_text="مثل ۱۴۰۵/۰۱/۱۵")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        post_field: Any = self.fields["post"]
        post_field.choices = [("", "— بعداً —")] + [
            (p.pk, f"{p.title} ({p.unit.name})")
            for p in Position.objects.filter(status="active").select_related("unit")
        ]
        shift_field = self.fields["shift"]
        shift_field.widget = forms.Select(
            choices=[("", "—")] + [(s.name, s.name) for s in Shift.objects.filter(status="active")]
        )


@require_permission("people.import")
@require_second_factor
def people_add(request: HttpRequest) -> HttpResponse:
    form = PersonForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        post = Position.objects.filter(pk=d["post"]).first() if d["post"] else None
        try:
            with system_context():
                person = hr_import.add_person(
                    actor=request.person,  # type: ignore[attr-defined]
                    data={
                        k: d[k] or ""
                        for k in (
                            "employee_code",
                            "first_name",
                            "last_name",
                            "phone",
                            "national_id",
                            "shift",
                            "hire_date",
                        )
                    },
                    post=post,
                )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"{person.full_name} اضافه شد.")
            return redirect("person_profile", person_id=person.pk)
    return render(request, "people/add.html", {"form": form, "nav": "home"})


# --- HR API source ----------------------------------------------------------------------------------


class ApiSourceForm(forms.Form):
    name = forms.CharField(label="نام منبع", max_length=100)
    url = forms.URLField(label="نشانی API", assume_scheme="https")
    api_key = forms.CharField(
        label="کلید API",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="خالی بگذارید تا کلید قبلی بماند.",
    )
    auth_header = forms.CharField(label="نام هدر کلید", initial="Authorization", max_length=60)
    records_path = forms.CharField(
        label="مسیر فهرست در پاسخ (مثل data.items)", required=False, max_length=100
    )
    is_enabled = forms.BooleanField(label="همگام‌سازی زمان‌بندی‌شده فعال باشد", required=False, initial=True)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for key, label in FIELDS.items():
            self.fields[f"map_{key}"] = forms.CharField(
                label=f"نام فیلد «{label}» در پاسخ API", required=key in REQUIRED, max_length=100
            )


@require_permission("people.import")
@require_second_factor
def hr_api_source(request: HttpRequest, source_id: int | None = None) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    with system_context():
        source = get_object_or_404(HrApiSource, pk=source_id) if source_id else None
        initial: dict[str, Any] = {}
        if source is not None:
            initial = {
                "name": source.name,
                "url": source.url,
                "auth_header": source.auth_header,
                "records_path": source.records_path,
                "is_enabled": source.is_enabled,
            }
            initial.update({f"map_{k}": v for k, v in source.mapping.items()})
        form = ApiSourceForm(request.POST or None, initial=initial)
        if request.method == "POST" and request.POST.get("action") == "preview" and source is not None:
            try:
                job = hr_api.preview_from_api(
                    actor=actor,
                    source=source,
                    deactivate_missing=bool(request.POST.get("deactivate_missing")),
                )
            except (hr_api.HrApiError, hr_import.HrImportError) as exc:
                messages.error(request, str(exc))
                return redirect("hr_api_source_edit", source_id=source.pk)
            return redirect("people_import_preview", job_id=job.pk)
        if request.method == "POST" and form.is_valid():
            d = form.cleaned_data
            source = source or HrApiSource()
            source.name, source.url, source.auth_header = d["name"], d["url"], d["auth_header"]
            source.records_path, source.is_enabled = d["records_path"], d["is_enabled"]
            source.mapping = {k: d[f"map_{k}"] for k in FIELDS if d.get(f"map_{k}")}
            if d["api_key"]:
                hr_api.set_api_key(source, d["api_key"])
            source.save()
            log_event(
                "hr.api_source_saved",
                actor=actor,
                obj=source,
                after={"name": source.name, "url": source.url, "mapping": source.mapping},
            )
            messages.success(request, "منبع API ذخیره شد.")
            return redirect("hr_api_source_edit", source_id=source.pk)
    return render(request, "people/api_source.html", {"form": form, "source": source, "nav": "home"})


# --- bulk assignment --------------------------------------------------------------------------------


def _filters_from(request: HttpRequest) -> bulk.Filters:
    def as_int(name: str) -> int | None:
        value = request.GET.get(name, "")
        return int(value) if value.isdigit() else None

    return bulk.Filters(
        unit_id=as_int("unit"),
        shift_id=as_int("shift"),
        position_id=as_int("post"),
        no_superior=request.GET.get("no_superior") == "1",
        query=request.GET.get("q", "").strip(),
    )


def _target(kind: str, raw: str) -> Any:
    if kind in (BulkKind.SET_SUPERIOR, BulkKind.SET_SHIFT_SUPERVISOR):
        return Person.objects.filter(employee_code=raw.strip()).first()
    if not raw.isdigit():
        return None
    if kind == BulkKind.SET_SHIFT:
        return Shift.objects.filter(pk=int(raw), status="active").first()
    if kind == BulkKind.MOVE_UNIT:
        return Position.objects.filter(pk=int(raw)).select_related("unit").first()
    return None


@require_permission("bulk.assign")
def bulk_assign(request: HttpRequest) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    filters = _filters_from(request)
    people = list(bulk.filter_people(filters)[:500])
    if request.method == "POST":
        kind = request.POST.get("kind", "")
        preview: bulk.Preview | None = None
        if request.POST.get("source") == "file":
            upload = request.FILES.get("file")
            try:
                if upload is None:
                    raise bulk.BulkError("فایل را انتخاب کنید.")
                preview = bulk.plan_from_rows(bulk.read_pairs(upload.name or "", upload.read()))
            except (bulk.BulkError, hr_import.HrImportError) as exc:
                messages.error(request, str(exc))
                return redirect(request.get_full_path())
        else:
            if kind not in BulkKind.values:
                messages.error(request, "عملیات را انتخاب کنید.")
                return redirect(request.get_full_path())
            if request.POST.get("all_results") == "1":
                chosen = list(bulk.filter_people(filters))
            else:
                ids = {int(i) for i in request.POST.getlist("people") if i.isdigit()}
                chosen = [p for p in bulk.filter_people(bulk.Filters()) if p.pk in ids]
            if not chosen:
                messages.error(request, "هیچ فردی انتخاب نشده است.")
                return redirect(request.get_full_path())
            target = _target(kind, request.POST.get("target", ""))
            if target is None:
                messages.error(request, "مقصد عملیات پیدا نشد.")
                return redirect(request.get_full_path())
            preview = bulk.plan(kind, chosen, target)
        request.session[BULK_KEY] = {
            "kind": preview.kind,
            "items": [
                {
                    "person": i.person.pk,
                    "before": i.before,
                    "after": i.after,
                    "from": i.before_label,
                    "to": i.after_label,
                }
                for i in preview.ok_items
            ],
            "filters": filters.as_dict(),
        }
        return render(request, "people/bulk_preview.html", {"preview": preview, "nav": "home"})
    ops = BulkOperation.objects.filter(applied_at__isnull=False).order_by("-id")[:10]
    return render(
        request,
        "people/bulk.html",
        {
            "people": people,
            "filters": filters,
            "units": Unit.objects.filter(status="active").order_by("name"),
            "shifts": Shift.objects.filter(status="active"),
            "posts": Position.objects.filter(status="active").select_related("unit").order_by("title"),
            "kinds": BulkKind.choices,
            "ops": ops,
            "now": timezone.now(),
            "actor": actor,
            "nav": "home",
        },
    )


@require_permission("bulk.assign")
def bulk_apply(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return redirect("bulk_assign")
    stored = request.session.pop(BULK_KEY, None)
    if not stored or not stored["items"]:
        messages.error(request, "پیش‌نمایش منقضی شده است؛ دوباره انتخاب کنید.")
        return redirect("bulk_assign")
    preview = bulk.Preview(kind=stored["kind"])
    people = {p.pk: p for p in Person.objects.filter(pk__in=[i["person"] for i in stored["items"]])}
    for i in stored["items"]:
        if i["person"] in people:
            preview.items.append(
                bulk.Item(
                    person=people[i["person"]],
                    before=i["before"],
                    after=i["after"],
                    before_label=i["from"],
                    after_label=i["to"],
                )
            )
    try:
        op = bulk.apply(actor=request.person, preview=preview, filters=stored.get("filters"))  # type: ignore[attr-defined]
    except bulk.BulkError as exc:
        messages.error(request, str(exc))
        return redirect("bulk_assign")
    messages.success(
        request,
        f"عملیات روی {len(op.changes)} نفر اعمال شد. تا {get_int('bulk.undo_hours')} ساعت قابل برگشت است.",
    )
    return redirect("bulk_assign")


@require_permission("bulk.assign")
def bulk_undo(request: HttpRequest, op_id: int) -> HttpResponse:
    if request.method != "POST":
        return redirect("bulk_assign")
    op = get_object_or_404(BulkOperation, pk=op_id)
    try:
        result = bulk.undo(actor=request.person, op=op)  # type: ignore[attr-defined]
    except bulk.BulkError as exc:
        messages.error(request, str(exc))
    else:
        text = f"{result['restored']} مورد برگردانده شد."
        if result["conflicts"]:
            text += f" {result['conflicts']} مورد بعداً تغییر کرده بود و دست نخورد."
        messages.success(request, text)
    return redirect("bulk_assign")


# --- profile and search -----------------------------------------------------------------------------


@require_login
def profile_me(request: HttpRequest) -> HttpResponse:
    me: Person = request.person  # type: ignore[attr-defined]
    if request.method == "POST" and request.POST.get("action") == "photo":
        upload = request.FILES.get("photo")
        if upload is None:
            messages.error(request, "عکس را انتخاب کنید.")
        else:
            try:
                stored = store_upload(
                    owner=me,
                    data=upload.read(),
                    kind="photo",
                    purpose="profile_photo",
                    original_name=upload.name or "photo",
                )
            except FileRejectedError as exc:
                messages.error(request, str(exc))
            else:
                before = me.photo_file_id
                Person.objects.filter(pk=me.pk).update(photo_file=stored, updated_at=timezone.now())
                log_event(
                    "person.photo_changed",
                    actor=me,
                    obj=me,
                    before={"photo": before},
                    after={"photo": stored.pk},
                )
                messages.success(request, "عکس پروفایل ذخیره شد.")
        return redirect("profile_me")
    card = profile_card(me.pk)
    return render(request, "people/profile.html", {"card": card, "is_me": True, "nav": "me"})


@require_permission("people.view")
def person_profile(request: HttpRequest, person_id: int) -> HttpResponse:
    viewer: Person = request.person  # type: ignore[attr-defined]
    if request.method == "POST" and request.POST.get("action") == "unlock":
        if not can(viewer, "people.manage"):
            raise Http404
        from identity.auth import unlock_account

        with system_context():
            unlock_account(actor=viewer, person=get_object_or_404(Person, pk=person_id))
        messages.success(request, "قفل حساب باز شد.")
        return redirect("person_profile", person_id=person_id)
    if request.method == "POST" and request.POST.get("action") == "phone_visibility":
        if not can(viewer, "people.manage"):
            raise Http404
        value = request.POST.get("phone_visibility", "")
        if value in PhoneVisibility.values:
            with system_context():
                person = get_object_or_404(Person, pk=person_id)
                before = person.phone_visibility
                Person.objects.filter(pk=person.pk).update(phone_visibility=value, updated_at=timezone.now())
                log_event(
                    "person.phone_visibility_changed",
                    actor=viewer,
                    obj=person,
                    before={"phone_visibility": before},
                    after={"phone_visibility": value},
                )
            messages.success(request, "نمایش شماره تماس ذخیره شد.")
        return redirect("person_profile", person_id=person_id)
    card = profile_card(person_id)
    if card is None:
        raise Http404
    return render(
        request,
        "people/profile.html",
        {
            "card": card,
            "is_me": card.id == viewer.pk,
            "can_manage": can(viewer, "people.manage"),
            "nav": "search",
        },
    )


@require_permission("people.view")
def people_search(request: HttpRequest) -> HttpResponse:
    query = request.GET.get("q", "").strip()
    results = search_people(query) if query else []
    template = "people/_results.html" if request.headers.get("HX-Request") else "people/search.html"
    if request.GET.get("pick") and request.headers.get("HX-Request"):
        template = "people/_pick.html"  # checkboxes for pickers (small chat groups, channel members)
    field = request.GET.get("field", "")
    one = field if field.replace("_", "").isalnum() and field.isascii() else ""  # a form's person field
    many = request.GET.get("name", "")
    many = many if many in ("to", "cc") else "people"  # letter recipients / carbon copies
    return render(
        request, template, {"query": query, "results": results, "nav": "search", "one": one, "many": many}
    )
