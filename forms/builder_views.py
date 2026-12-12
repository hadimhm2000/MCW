"""Admin form builder pages (map 11.3): new form, import from PDF/image, builder, versions."""

from __future__ import annotations

import json
from typing import Any

from django.contrib import messages as flash
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.files import FileRejectedError
from core.permissions import require_permission
from forms import builder, form_import
from forms.library import FormError
from forms.models import Form, FormCategory, FormImport, FormVersion
from identity.models import Person
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


@require_permission("forms.build")
def form_new(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        try:
            cat = request.POST.get("category", "")
            form = builder.create_form(
                person, request.POST.get("title", ""), category_id=int(cat) if cat.isdigit() else None
            )
            return redirect("form_build", form_id=form.pk)
        except FormError as exc:
            flash.error(request, str(exc))
    categories = FormCategory.objects.filter(status="active").order_by("sort_order", "name")
    return render(
        request, "forms/new.html", {"categories": categories, "nav": "me", **header_context(person)}
    )


@require_permission("forms.build")
def form_import_view(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            flash.error(request, "فایل را انتخاب کنید.")
        elif not request.POST.get("blank"):
            flash.error(request, "فقط فرم خالی بارگذاری شود؛ تأیید کنید که فرم پر نشده است.")
        else:
            try:
                job = form_import.start_import(
                    person, upload.read(), upload.name or "", request.POST.get("title", "")
                )
                return redirect("form_build", form_id=job.form_id)
            except (FormError, FileRejectedError) as exc:
                flash.error(request, str(exc))
    return render(
        request,
        "forms/import.html",
        {"note": form_import.HONEST_NOTE, "nav": "me", **header_context(person)},
    )


def _builder_context(form: Form) -> dict[str, Any]:
    draft = builder.draft_of(form)
    job = FormImport.objects.filter(form=form).order_by("-id").first()
    return {
        "form": form,
        "draft": draft,
        "schema": builder.working_schema(form),
        "field_types": builder.FIELD_TYPES,
        "job": job,
        "pages": [reverse("file_download", args=[pk]) for pk in (job.page_files if job else [])],
        "note": form_import.HONEST_NOTE,
        "publish_block": builder.can_publish(form, draft, reviewed=True),
        "needs_review": form.needs_review or bool(draft and draft.from_import),
        "versions": builder.versions(form),
    }


@require_permission("forms.build")
def form_build(request: HttpRequest, form_id: int) -> HttpResponse:
    person = _person(request)
    form = get_object_or_404(Form.objects.select_related("current_version"), pk=form_id)
    if request.method == "POST":
        action = request.POST.get("action", "save")
        try:
            if action == "save":
                try:
                    raw = json.loads(request.POST.get("schema", ""))
                except ValueError as exc:
                    raise FormError("ساختار فرم خوانده نشد.") from exc
                builder.save_draft(person, form, raw)
            if action == "publish":
                version = builder.publish(person, form, reviewed=bool(request.POST.get("reviewed")))
                flash.success(request, f"نسخه {version.version_no} منتشر شد.")
            else:
                flash.success(request, "پیش‌نویس ذخیره شد.")
        except FormError as exc:
            flash.error(request, str(exc))
        return redirect("form_build", form_id=form.pk)
    if request.headers.get("HX-Request") and request.GET.get("poll"):
        return render(request, "forms/_import_status.html", _builder_context(form))
    return render(
        request,
        "forms/builder.html",
        {**_builder_context(form), "nav": "me", **header_context(person)},
    )


@require_permission("forms.build")
def form_version(request: HttpRequest, form_id: int, version_no: int) -> HttpResponse:
    person = _person(request)
    version = FormVersion.objects.filter(form_id=form_id, version_no=version_no).first()
    if version is None:
        raise Http404
    return render(
        request,
        "forms/version.html",
        {
            "form": version.form,
            "version": version,
            "rows": builder.render_rows(version.schema, {}, preview=True),
            "nav": "me",
            **header_context(person),
        },
    )
