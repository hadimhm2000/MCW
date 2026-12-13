"""Organization tree page (step 1.8) and tree export/import for edit mode."""

from __future__ import annotations

import json
from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from core.activity import log_event
from core.configio import ConfigError, apply_config, config_to_xlsx, export_config, parse_upload, plan_config
from core.permissions import require_permission
from core.rls import system_context
from org.access import can
from org.tree import build_tree, filter_tree, tree_stats

TREE_SECTIONS = ("templates", "units", "positions")
IMPORT_KEY = "kh_tree_import"


def _tree_only(data: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in data.items() if k not in ("shifts", "settings", "holidays")}
    out.update({"shifts": [], "settings": {}, "holidays": []})
    return out


@require_permission("org.view")
def org_tree(request: HttpRequest) -> HttpResponse:
    person = request.person  # type: ignore[attr-defined]
    can_edit = can(person, "org.edit")
    edit_mode = can_edit and request.GET.get("edit") == "1"
    query = request.GET.get("q", "").strip()
    roots = build_tree()
    stats = tree_stats(roots)
    if query:
        roots = filter_tree(roots, query)
    context = {
        "nav": "org",
        "roots": roots,
        "stats": stats,
        "query": query,
        "can_edit": can_edit,
        "edit_mode": edit_mode,
        "searching": bool(query),
    }
    template = "org/_tree.html" if request.headers.get("HX-Request") else "org/tree.html"
    return render(request, template, context)


@require_permission("org.edit")
def tree_export(request: HttpRequest) -> HttpResponse:
    data = _tree_only(export_config())
    data["title"] = "درخت سازمانی"
    log_event("org.tree_exported", actor=request.person, object_type="org_tree", object_id="all")  # type: ignore[attr-defined]
    stamp = timezone.localdate().isoformat()
    if request.GET.get("format") == "xlsx":
        response = HttpResponse(
            config_to_xlsx(data),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="org-tree-{stamp}.xlsx"'
        return response
    response = HttpResponse(
        json.dumps(data, ensure_ascii=False, indent=2), content_type="application/json; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="org-tree-{stamp}.json"'
    return response


@require_permission("org.edit")
def tree_import(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {"nav": "home"}
    if request.method == "POST" and request.POST.get("action") == "confirm":
        data = request.session.pop(IMPORT_KEY, None)
        if not data:
            messages.error(request, "پیش‌نمایش منقضی شده است؛ فایل را دوباره انتخاب کنید.")
            return redirect("org_tree_import")
        with system_context():
            plan = apply_config(data, actor=request.person, source="tree-import")  # type: ignore[attr-defined]
        if plan.ok:
            messages.success(request, f"درخت وارد شد: {len(plan.create)} مورد جدید.")
            return redirect("/org/?edit=1")
        for err in plan.errors[:20]:
            messages.error(request, err)
        return redirect("org_tree_import")
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "فایل را انتخاب کنید.")
            return redirect("org_tree_import")
        try:
            data = _tree_only(parse_upload(upload.name or "", upload.read()))
        except ConfigError as exc:
            messages.error(request, str(exc))
            return redirect("org_tree_import")
        with system_context():
            plan = plan_config(data)
        context["plan"] = plan
        if plan.ok:
            request.session[IMPORT_KEY] = data
    return render(request, "org/import.html", context)


@require_permission("org.view")
def branch_chart(request: HttpRequest) -> HttpResponse:
    """«نمودار شاخه‌ها»: one superior post, its branches and their posts."""
    from org.branches import chart_for, default_tabs, superiors
    from work.routing import primary_position

    person = request.person  # type: ignore[attr-defined]
    roots = build_tree()
    own = primary_position(person)
    own_ids = {own.pk} if own else set()
    tabs = default_tabs(roots, own_ids)
    all_superiors = superiors(roots)
    try:
        selected = int(request.GET.get("p", ""))
    except ValueError:
        selected = (tabs[0].position_id or 0) if tabs else 0
    chart = chart_for(roots, selected) if selected else None
    if chart is not None and all(t.position_id != selected for t in tabs):
        tabs = [*tabs, chart.node]
    return render(
        request,
        "org/branches.html",
        {"nav": "org", "tabs": tabs, "all_superiors": all_superiors, "chart": chart, "selected": selected},
    )
