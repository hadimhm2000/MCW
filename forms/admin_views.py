"""Admin: form categories and per-form settings (category, keywords, owner unit, confidentiality,
visibility and approval path). The builder itself is forms.builder_views (step 3.7)."""

from __future__ import annotations

from typing import Any

from django.contrib import messages as flash
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from core.permissions import require_permission
from forms import library
from forms.models import Confidentiality, Form, FormCategory, FormFlow, VisibilityTarget
from identity.models import Person
from org.models import PermissionTemplate, Position, Unit
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _int(raw: Any) -> int | None:
    return int(raw) if str(raw or "").isdigit() else None


@require_permission("forms.build")
def form_admin_list(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    forms = Form.objects.select_related("category", "owner_unit").order_by("status", "title")
    return render(request, "forms/admin_list.html", {"forms": forms, "nav": "me", **header_context(person)})


@require_permission("forms.build")
def categories(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        try:
            if _int(request.POST.get("toggle")):
                library.toggle_category(
                    person, get_object_or_404(FormCategory, pk=_int(request.POST["toggle"]))
                )
            else:
                cat = FormCategory.objects.filter(pk=_int(request.POST.get("id")) or 0).first()
                library.save_category(
                    person,
                    request.POST.get("name", ""),
                    category=cat,
                    parent_id=_int(request.POST.get("parent")),
                    sort_order=_int(request.POST.get("sort_order")) or 0,
                )
            flash.success(request, "ذخیره شد.")
        except library.FormError as exc:
            flash.error(request, str(exc))
        return redirect("form_categories")
    rows = FormCategory.objects.order_by("sort_order", "name")
    return render(request, "forms/categories.html", {"rows": rows, "nav": "me", **header_context(person)})


@require_permission("forms.build")
def form_settings(request: HttpRequest, form_id: int) -> HttpResponse:
    person = _person(request)
    form = get_object_or_404(Form, pk=form_id)
    flow, _ = FormFlow.objects.get_or_create(form=form)
    if request.method == "POST":
        section = request.POST.get("section")
        try:
            if section == "meta":
                library.update_meta(
                    person,
                    form,
                    title=request.POST.get("title", ""),
                    description=request.POST.get("description", "")[:500],
                    keywords=request.POST.get("keywords", "")[:500],
                    category_id=_int(request.POST.get("category")),
                    owner_unit_id=_int(request.POST.get("owner_unit")),
                    confidentiality=request.POST.get("confidentiality", Confidentiality.NORMAL),
                    requires_approver_signature=bool(request.POST.get("requires_approver_signature")),
                )
            elif section == "status":
                library.set_status(person, form, request.POST.get("status", ""))
            elif section == "visibility":
                target_id = _int(request.POST.get("target_id"))
                if target_id:
                    library.set_visibility(
                        person,
                        form,
                        request.POST.get("target_type", ""),
                        target_id,
                        request.POST.get("on") != "0",
                    )
            elif section == "flow":
                steps = []
                for i in range(int(request.POST.get("count", "0") or 0) + 1):
                    positions = [p for p in request.POST.getlist(f"positions_{i}") if p.isdigit()]
                    if positions:
                        steps.append(
                            {"mode": request.POST.get(f"mode_{i}", "approve"), "positions": positions}
                        )
                library.set_flow(person, form, steps, bool(request.POST.get("direct")))
            flash.success(request, "ذخیره شد.")
        except library.FormError as exc:
            flash.error(request, str(exc))
        return redirect("form_settings", form_id=form.pk)
    active_posts = Position.objects.filter(status="active").order_by("title")
    return render(
        request,
        "forms/settings.html",
        {
            "form": form,
            "flow": flow,
            "flow_steps": list(enumerate(flow.steps)),
            "new_step": len(flow.steps),
            "categories": FormCategory.objects.filter(status="active").order_by("sort_order", "name"),
            "units": Unit.objects.filter(status="active").order_by("name"),
            "positions": active_posts,
            "templates": PermissionTemplate.objects.order_by("name"),
            "visibility": library.visibility_rows(form),
            "targets": VisibilityTarget.choices,
            "confidentiality": Confidentiality.choices,
            "nav": "me",
            **header_context(person),
        },
    )
