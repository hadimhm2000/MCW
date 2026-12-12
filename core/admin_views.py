"""Admin screens of step 1.7: factory settings, holidays, configuration export/import.

All of them need `settings.manage`. Every change goes through the audited services
(set_setting / reset_setting / apply_config / log_event).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from typing import Any

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.activity import log_event
from core.config import SettingError, get_setting, reset_setting, set_setting, validate
from core.configio import ConfigError, apply_config, config_to_xlsx, export_config, parse_upload, plan_config
from core.files import FileRejectedError, store_upload
from core.jalali import parse_user_date
from core.models import Holiday
from core.permissions import require_permission
from core.rls import system_context
from core.settings_registry import DEFINITIONS, GROUPS, SettingDef

IMPORT_KEY = "kh_config_import"


# --- factory settings ----------------------------------------------------------


def _display(definition: SettingDef, value: Any) -> str:
    if definition.type in ("list", "dict"):
        return json.dumps(value, ensure_ascii=False, indent=2)
    if definition.type == "bool":
        return "on" if value else ""
    return "" if value is None else str(value)


def parse_setting_input(definition: SettingDef, raw: str | None) -> Any:
    """Turn a form value into the typed value the registry expects."""
    text = (raw or "").strip()
    if definition.type == "bool":
        return text in ("on", "true", "1")
    if definition.type == "int":
        from core.text import normalize_fa

        try:
            return int(normalize_fa(text))
        except ValueError:
            raise SettingError("یک عدد صحیح وارد کنید.") from None
    if definition.type in ("list", "dict"):
        try:
            return json.loads(text or ("[]" if definition.type == "list" else "{}"))
        except json.JSONDecodeError:
            raise SettingError("ساختار JSON درست نیست.") from None
    return text


@require_permission("settings.manage")
def factory_settings(request: HttpRequest) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    errors: dict[str, str] = {}
    if request.method == "POST":
        key = request.POST.get("key", "")
        definition = next((d for d in DEFINITIONS if d.key == key), None)
        if definition is None:
            messages.error(request, "تنظیم ناشناخته است.")
            return redirect("factory_settings")
        if request.POST.get("action") == "reset":
            reset_setting(key, actor=actor)
            messages.success(request, f"«{definition.label}» به مقدار پیش‌فرض برگشت.")
            return redirect(f"{request.path}#s-{key}")
        try:
            value = validate(definition, parse_setting_input(definition, request.POST.get("value")))
            set_setting(key, value, actor=actor)
        except SettingError as exc:
            errors[key] = str(exc)
        else:
            messages.success(request, f"«{definition.label}» ذخیره شد.")
            return redirect(f"{request.path}#s-{key}")

    groups = []
    for group_key, group_label in GROUPS.items():
        items = []
        for d in DEFINITIONS:
            if d.group != group_key:
                continue
            value = get_setting(d.key)
            items.append(
                {
                    "def": d,
                    "value": _display(d, value),
                    "default": _display(d, d.default),
                    "is_default": value == d.default,
                    "error": errors.get(d.key, ""),
                    "multiline": d.type in ("list", "dict"),
                }
            )
        if items:
            groups.append({"key": group_key, "label": group_label, "items": items})
    return render(request, "admin/settings.html", {"groups": groups, "nav": "home"})


@require_permission("settings.manage")
def upload_logo(request: HttpRequest) -> HttpResponse:
    upload = request.FILES.get("logo")
    if request.method != "POST" or upload is None:
        return redirect("factory_settings")
    try:
        with system_context():
            stored = store_upload(
                owner=request.person,  # type: ignore[attr-defined]
                data=upload.read(),
                kind="logo",
                purpose="logo",
                original_name=upload.name or "logo",
            )
    except FileRejectedError as exc:
        messages.error(request, str(exc))
        return redirect("factory_settings")
    set_setting("factory.logo_file_id", stored.pk, actor=request.person)  # type: ignore[attr-defined]
    messages.success(request, "لوگو ذخیره شد.")
    return redirect("factory_settings")


# --- holidays ----------------------------------------------------------------------


class HolidayForm(forms.Form):
    date = forms.CharField(label="تاریخ (شمسی)", help_text="مثل ۱۴۰۵/۰۱/۰۱")
    title = forms.CharField(label="عنوان", max_length=200)

    def __init__(self, *args: Any, instance: Holiday | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.instance = instance

    def clean_date(self) -> dt.date:
        try:
            value = parse_user_date(self.cleaned_data["date"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None
        clash = Holiday.objects.filter(date=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("برای این روز قبلاً تعطیلی ثبت شده است.")
        return value


@transaction.atomic
def save_holiday(*, actor: Any, day: dt.date, title: str, instance: Holiday | None = None) -> Holiday:
    if instance is None:
        holiday = Holiday.objects.create(date=day, title=title)
        log_event(
            "holiday.created", actor=actor, obj=holiday, after={"date": day.isoformat(), "title": title}
        )
        return holiday
    before = {"date": instance.date.isoformat(), "title": instance.title}
    instance.date, instance.title = day, title
    instance.save(update_fields=["date", "title", "updated_at"])
    log_event(
        "holiday.updated",
        actor=actor,
        obj=instance,
        before=before,
        after={"date": day.isoformat(), "title": title},
    )
    return instance


def import_holidays_csv(content: bytes, *, actor: Any) -> tuple[int, int, list[str]]:
    """CSV with columns date,title (Jalali or ISO dates). Returns (created, updated, errors)."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return 0, 0, ["فایل باید UTF-8 باشد."]
    created = updated = 0
    errors: list[str] = []
    rows = list(csv.reader(io.StringIO(text)))
    parsed: list[tuple[dt.date, str]] = []
    for number, row in enumerate(rows, start=1):
        if not row or not any(cell.strip() for cell in row):
            continue
        if number == 1 and row[0].strip().lower() in ("date", "تاریخ"):
            continue
        if len(row) < 2 or not row[1].strip():
            errors.append(f"ردیف {number}: عنوان خالی است.")
            continue
        try:
            parsed.append((parse_user_date(row[0]), row[1].strip()[:200]))
        except ValueError as exc:
            errors.append(f"ردیف {number}: {exc}")
    if errors:
        return 0, 0, errors
    with transaction.atomic():
        for day, title in parsed:
            existing = Holiday.objects.filter(date=day).first()
            if existing is None:
                save_holiday(actor=actor, day=day, title=title)
                created += 1
            elif existing.title != title:
                save_holiday(actor=actor, day=day, title=title, instance=existing)
                updated += 1
    return created, updated, []


@require_permission("settings.manage")
def holidays(request: HttpRequest) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    edit_id = request.GET.get("edit")
    instance = get_object_or_404(Holiday, pk=edit_id) if edit_id and edit_id.isdigit() else None
    initial = {}
    if instance is not None:
        import jdatetime

        initial = {
            "date": jdatetime.date.fromgregorian(date=instance.date).strftime("%Y/%m/%d"),
            "title": instance.title,
        }
    form = HolidayForm(request.POST or None, instance=instance, initial=initial)
    if request.method == "POST":
        if request.POST.get("action") == "csv":
            upload = request.FILES.get("csv")
            if upload is None:
                messages.error(request, "فایل CSV را انتخاب کنید.")
                return redirect("holidays")
            created, updated, errs = import_holidays_csv(upload.read(), actor=actor)
            if errs:
                for err in errs[:20]:
                    messages.error(request, err)
            else:
                messages.success(request, f"{created} تعطیلی اضافه و {updated} تعطیلی به‌روز شد.")
            return redirect("holidays")
        if form.is_valid():
            save_holiday(
                actor=actor,
                day=form.cleaned_data["date"],
                title=form.cleaned_data["title"].strip(),
                instance=instance,
            )
            messages.success(request, "تعطیلی ذخیره شد.")
            return redirect("holidays")
    year_start = timezone.localdate().replace(month=1, day=1)
    rows = Holiday.objects.filter(date__gte=year_start.replace(year=year_start.year - 1)).order_by("date")
    return render(
        request, "admin/holidays.html", {"form": form, "rows": rows, "editing": instance, "nav": "home"}
    )


# --- configuration export / import --------------------------------------------------


@require_permission("settings.manage")
def config_export(request: HttpRequest) -> HttpResponse:
    data = export_config()
    log_event("config.exported", actor=request.person, object_type="config", object_id="all")  # type: ignore[attr-defined]
    stamp = timezone.localdate().isoformat()
    if request.GET.get("format") == "xlsx":
        response = HttpResponse(
            config_to_xlsx(data),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="karghahyar-config-{stamp}.xlsx"'
        return response
    response = HttpResponse(
        json.dumps(data, ensure_ascii=False, indent=2), content_type="application/json; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="karghahyar-config-{stamp}.json"'
    return response


@require_permission("settings.manage")
def config_import(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {"nav": "home"}
    if request.method == "POST" and request.POST.get("action") == "confirm":
        data = request.session.get(IMPORT_KEY)
        if not data:
            messages.error(request, "پیش‌نمایش منقضی شده است؛ فایل را دوباره انتخاب کنید.")
            return redirect("config_import")
        with system_context():
            plan = apply_config(data, actor=request.person, source="import")  # type: ignore[attr-defined]
        request.session.pop(IMPORT_KEY, None)
        if plan.ok:
            messages.success(request, f"پیکربندی وارد شد: {len(plan.create)} مورد جدید.")
        else:
            for err in plan.errors[:20]:
                messages.error(request, err)
        return redirect("config_import")
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "فایل را انتخاب کنید.")
            return redirect("config_import")
        try:
            data = parse_upload(upload.name or "", upload.read())
        except ConfigError as exc:
            messages.error(request, str(exc))
            return redirect("config_import")
        with system_context():
            plan = plan_config(data)
        context["plan"] = plan
        if plan.ok:
            request.session[IMPORT_KEY] = data
    return render(request, "admin/config.html", context)
