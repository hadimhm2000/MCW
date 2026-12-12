"""Forms as configuration (core.configio extra section "forms"): starter packs and copy between factories.

A form row: {title, category, description, keywords, confidentiality, requires_approver_signature,
schema, visibility: [{"type": "all"} | {"type": "unit", "name"} | {"type": "template", "code"}],
direct_superior}. Loaded forms are ordinary published forms (version 1) that the admin edits freely.
Approval steps that name posts are not exported (posts differ between factories).
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from core.activity import log_event
from forms.builder import validate_schema
from forms.library import FormError, refresh_search
from forms.models import (
    Confidentiality,
    Form,
    FormCategory,
    FormFlow,
    FormStatus,
    FormVersion,
    FormVisibility,
)
from identity.models import Person


def export_section() -> list[dict[str, Any]]:
    from org.models import PermissionTemplate, Unit

    units = dict(Unit.objects.values_list("id", "name"))
    templates = dict(PermissionTemplate.objects.values_list("id", "code"))
    out = []
    for form in (
        Form.objects.filter(status=FormStatus.PUBLISHED, current_version__isnull=False)
        .select_related("category", "current_version")
        .order_by("id")
    ):
        if form.current_version is None:
            continue
        visibility = []
        for v in FormVisibility.objects.filter(form=form, removed_at__isnull=True):
            if v.target_type == "unit" and v.target_id in units:
                visibility.append({"type": "unit", "name": units[v.target_id]})
            elif v.target_type == "template" and v.target_id in templates:
                visibility.append({"type": "template", "code": templates[v.target_id]})
        flow = FormFlow.objects.filter(form=form).first()
        out.append(
            {
                "title": form.title,
                "category": form.category.name if form.category else "",
                "description": form.description,
                "keywords": form.keywords,
                "confidentiality": form.confidentiality,
                "requires_approver_signature": form.requires_approver_signature,
                "schema": form.current_version.schema,
                "visibility": visibility,
                "direct_superior": flow.default_to_direct_superior if flow else True,
            }
        )
    return out


def validate_section(items: list[Any], errors: list[str]) -> None:
    for item in items:
        if not isinstance(item, dict) or not str(item.get("title", "")).strip():
            errors.append("فرم بدون عنوان.")
            continue
        if item.get("confidentiality", "normal") not in Confidentiality.values:
            errors.append(f"سطح محرمانگی فرم «{item['title']}» نامعتبر است.")
        try:
            validate_schema(item.get("schema"))
        except FormError as exc:
            errors.append(f"فرم «{item['title']}»: {exc}")


def _visibility_targets(rules: list[dict[str, Any]]) -> list[tuple[str, int]]:
    from org.models import PermissionTemplate, Unit

    out: list[tuple[str, int]] = []
    for rule in rules:
        if rule.get("type") == "all":
            out += [
                ("unit", pk) for pk in Unit.objects.filter(parent__isnull=True).values_list("pk", flat=True)
            ]
        elif rule.get("type") == "unit":
            out += [
                ("unit", pk) for pk in Unit.objects.filter(name=rule.get("name")).values_list("pk", flat=True)
            ]
        elif rule.get("type") == "template":
            tpl = PermissionTemplate.objects.filter(code=rule.get("code")).first()
            if tpl is not None:
                out.append(("template", tpl.pk))
    return out


def run_section(items: list[Any], plan: Any, *, actor: Person | None, apply: bool) -> None:
    for item in items:
        title = str(item["title"]).strip()[:200]
        if Form.objects.filter(title=title).exists():
            plan.existing.append(f"فرم: {title}")
            continue
        plan.create.append(f"فرم: {title}")
        if not apply:
            continue
        category = None
        if item.get("category"):
            category, _ = FormCategory.objects.get_or_create(name=str(item["category"])[:120])
        form = Form(
            title=title,
            category=category,
            description=str(item.get("description", ""))[:500],
            keywords=str(item.get("keywords", ""))[:500],
            confidentiality=item.get("confidentiality", "normal"),
            requires_approver_signature=bool(item.get("requires_approver_signature")),
            status=FormStatus.PUBLISHED,
            created_by=actor,
        )
        refresh_search(form)
        form.save()
        version = FormVersion.objects.create(
            form=form,
            version_no=1,
            schema=validate_schema(item["schema"]),
            published_at=timezone.now(),
            published_by=actor,
        )
        form.current_version = version
        form.save(update_fields=["current_version"])
        FormFlow.objects.create(form=form, default_to_direct_superior=bool(item.get("direct_superior", True)))
        for target_type, target_id in _visibility_targets(list(item.get("visibility") or [])):
            FormVisibility.objects.create(form=form, target_type=target_type, target_id=target_id)
        log_event("form.imported", actor=actor, obj=form, after={"title": title})
