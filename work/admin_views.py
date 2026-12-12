"""Admin screens of step 2.1: request types (settings.manage) and per-post home buttons (org.edit)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import require_permission
from core.rls import system_context
from core.text import normalize_fa
from org.models import Position, Unit
from work import request_types as svc
from work.models import ButtonStyle, Priority, RequestType, TypeAction

IMPORT_KEY = "kh_request_type_import"


class RequestTypeForm(forms.Form):
    name = forms.CharField(label="عنوان (همان متن دکمه)", max_length=120)
    code = forms.CharField(
        label="کد انگلیسی",
        max_length=40,
        help_text="حروف کوچک انگلیسی، عدد، - یا _ ؛ مثل repair. در فایل‌ها و دکمه‌های پست به همین کد اشاره می‌شود.",
    )
    icon = forms.ChoiceField(label="آیکن", choices=[(i, i) for i in svc.ICONS])
    responder_unit_id = forms.TypedChoiceField(
        label="واحد پاسخگو", coerce=int, empty_value=None, required=False, choices=()
    )
    default_priority = forms.ChoiceField(label="اولویت پیش‌فرض", choices=Priority.choices)
    needs_approval = forms.BooleanField(label="نیاز به تأیید سرپرست دارد", required=False, initial=True)
    big_button = forms.BooleanField(label="می‌تواند دکمه بزرگ صفحه اصلی باشد", required=False, initial=True)
    button_style = forms.ChoiceField(label="رنگ دکمه", choices=ButtonStyle.choices)
    action = forms.ChoiceField(label="با زدن دکمه", choices=TypeAction.choices)
    due_urgent = forms.CharField(label="موعد فوری (ساعت)", required=False)
    due_important = forms.CharField(label="موعد مهم (ساعت)", required=False)
    due_normal = forms.CharField(label="موعد عادی (ساعت)", required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        units = Unit.objects.filter(status="active").order_by("sort_order", "id")
        unit_field = self.fields["responder_unit_id"]
        assert isinstance(unit_field, forms.TypedChoiceField)  # noqa: S101
        unit_field.choices = [("", "— بدون واحد پاسخگو —"), *[(u.pk, u.name) for u in units]]
        defaults = svc.default_due_hours()
        for prio in Priority.values:
            self.fields[f"due_{prio}"].widget.attrs["placeholder"] = f"پیش‌فرض: {defaults.get(prio, '')}"


def _initial(rtype: RequestType) -> dict[str, Any]:
    due = rtype.due_hours or {}
    return {
        "name": rtype.name,
        "code": rtype.code,
        "icon": rtype.icon,
        "responder_unit_id": rtype.responder_unit_id,
        "default_priority": rtype.default_priority,
        "needs_approval": rtype.needs_supervisor_approval,
        "big_button": rtype.big_button,
        "button_style": rtype.button_style,
        "action": rtype.action,
        **{f"due_{p}": due.get(p, "") for p in Priority.values},
    }


@require_permission("settings.manage")
def type_list(request: HttpRequest) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    if request.method == "POST":
        rtype = get_object_or_404(RequestType, pk=request.POST.get("type_id"))
        action = request.POST.get("action")
        with system_context():
            if action in ("up", "down"):
                svc.move(actor=actor, rtype=rtype, direction=-1 if action == "up" else 1)
            elif action in ("disable", "enable"):
                svc.set_active(actor=actor, rtype=rtype, active=action == "enable")
                messages.success(request, f"«{rtype.name}» {'فعال' if action == 'enable' else 'غیرفعال'} شد.")
        return redirect("request_types")
    types = list(RequestType.objects.select_related("responder_unit").order_by("sort_order", "id"))
    return render(request, "work/admin/types.html", {"types": types, "defaults": svc.default_due_hours()})


@require_permission("settings.manage")
def type_edit(request: HttpRequest, type_id: int | None = None) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    rtype = get_object_or_404(RequestType, pk=type_id) if type_id else None
    form = RequestTypeForm(request.POST or None, initial=_initial(rtype) if rtype else None)
    if request.method == "POST" and form.is_valid():
        data = {**form.cleaned_data, "sort_order": rtype.sort_order if rtype else 0}
        data["needs_approval"] = bool(form.cleaned_data["needs_approval"])
        clean, errors = svc.clean_type(data)
        if not errors:
            try:
                with system_context():
                    saved = svc.save_type(actor=actor, clean=clean, rtype=rtype)
            except svc.RequestTypeError as exc:
                errors.append(str(exc))
            else:
                messages.success(request, f"نوع درخواست «{saved.name}» ذخیره شد.")
                return redirect("request_types")
        for error in errors:
            form.add_error(None, error)
    return render(request, "work/admin/type_form.html", {"form": form, "rtype": rtype})


@require_permission("settings.manage")
def type_import(request: HttpRequest) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    preview = None
    if request.method == "POST" and request.POST.get("action") == "apply":
        rows = request.session.get(IMPORT_KEY)
        if not rows:
            messages.error(request, "پیش‌نمایشی برای اعمال وجود ندارد. فایل را دوباره بفرستید.")
            return redirect("request_types_import")
        try:
            with system_context():
                result = svc.apply_import(actor=actor, rows=rows)
        except svc.RequestTypeError as exc:
            messages.error(request, str(exc))
            return redirect("request_types_import")
        request.session.pop(IMPORT_KEY, None)
        counts = result.counts
        messages.success(request, f"{counts['new']} نوع تازه و {counts['changed']} نوع به‌روز شد.")
        return redirect("request_types")
    if request.method == "POST" and request.FILES.get("file"):
        upload = request.FILES.get("file")
        assert upload is not None  # noqa: S101
        try:
            rows = svc.read_file(upload.name or "", upload.read())
        except svc.RequestTypeError as exc:
            messages.error(request, str(exc))
            return redirect("request_types_import")
        except Exception:
            messages.error(request, "فایل قابل خواندن نیست.")
            return redirect("request_types_import")
        preview = svc.preview_import(rows)
        request.session[IMPORT_KEY] = rows
    return render(request, "work/admin/type_import.html", {"preview": preview, "columns": svc.FILE_COLUMNS})


@require_permission("settings.manage")
def type_export(request: HttpRequest, fmt: str) -> HttpResponse:
    rows = svc.export_rows()
    if fmt == "xlsx":
        response = HttpResponse(
            svc.rows_to_xlsx(rows),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="request_types.xlsx"'
        return response
    response = HttpResponse(svc.rows_to_csv(rows), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="request_types.csv"'
    return response


# --- home buttons per post ------------------------------------------------------------------------


@require_permission("org.edit")
def home_buttons(request: HttpRequest) -> HttpResponse:
    query = normalize_fa(request.GET.get("q", "")).strip()
    positions = (
        Position.objects.filter(status="active", is_board=False)
        .select_related("unit")
        .order_by("unit__sort_order", "sort_order", "id")
    )
    rows = [
        p
        for p in positions
        if not query or query in normalize_fa(p.title) or query in normalize_fa(p.unit.name)
    ]
    names = {t.code: t.name for t in RequestType.objects.all()}
    return render(
        request,
        "work/admin/home_buttons.html",
        {"rows": rows, "names": names, "q": request.GET.get("q", ""), "has_types": bool(names)},
    )


@require_permission("org.edit")
def home_buttons_edit(request: HttpRequest, position_id: int) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    position = get_object_or_404(Position, pk=position_id, status="active")
    types = list(RequestType.objects.filter(status="active", big_button=True).order_by("sort_order", "id"))
    limit = svc.max_buttons()
    error = ""
    if request.method == "POST":
        codes = [request.POST.get(f"slot{i}", "") for i in range(limit)]
        try:
            with system_context():
                svc.set_buttons(actor=actor, position=position, codes=codes)
        except svc.RequestTypeError as exc:
            error = str(exc)
        else:
            messages.success(request, f"دکمه‌های «{position.title}» ذخیره شد.")
            return redirect("home_buttons_edit", position_id=position.pk)
    current = list(position.home_buttons or [])
    slots = [current[i] if i < len(current) else "" for i in range(limit)]
    others = (
        Position.objects.filter(status="active", is_board=False)
        .exclude(pk=position.pk)
        .select_related("unit")
        .order_by("unit__sort_order", "sort_order", "id")
    )
    return render(
        request,
        "work/admin/home_buttons_edit.html",
        {"position": position, "types": types, "slots": slots, "others": others, "error": error},
    )


@require_POST
@require_permission("org.edit")
def home_buttons_copy(request: HttpRequest, position_id: int) -> HttpResponse:
    actor = request.person  # type: ignore[attr-defined]
    source = get_object_or_404(Position, pk=position_id, status="active")
    ids = [int(x) for x in request.POST.getlist("targets") if x.isdigit()]
    if request.POST.get("same_template"):
        ids += list(
            Position.objects.filter(status="active", template_id=source.template_id).values_list(
                "pk", flat=True
            )
        )
    targets = list(Position.objects.filter(pk__in=set(ids), status="active", is_board=False))
    if not targets:
        messages.error(request, "هیچ پستی برای رونوشت انتخاب نشده است.")
        return redirect("home_buttons_edit", position_id=source.pk)
    try:
        with system_context():
            changed = svc.copy_buttons(actor=actor, source=source, targets=targets)
    except svc.RequestTypeError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"دکمه‌ها روی {changed} پست رونوشت شد.")
    return redirect("home_buttons_edit", position_id=source.pk)
