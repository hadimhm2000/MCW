"""Form library and the «ثبت درخواست» page (map 11.1, 11.2).

Visibility has one source of truth: the SQL function kh_form_visible_to (forms migration 0002), used
both by the RLS policy and here, so the list, the search and a direct URL all agree.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.db.models.expressions import RawSQL
from django.utils import timezone

from core.activity import log_event, snapshot
from core.text import search_key
from forms.models import (
    Confidentiality,
    Form,
    FormCategory,
    FormFavorite,
    FormFlow,
    FormStatus,
    FormVisibility,
    Submission,
    VisibilityTarget,
)
from identity.models import Person
from org.access import can


class FormError(ValueError):
    """User-facing (Persian) refusal."""


def _visible_sql(person: Person) -> RawSQL:
    return RawSQL("kh_form_visible_to(%s, forms.id)", [person.pk])


def visible_forms(person: Person) -> QuerySet[Form]:
    return (
        Form.objects.filter(status=FormStatus.PUBLISHED, current_version__isnull=False)
        .alias(ok=_visible_sql(person))
        .filter(ok=True)
        .select_related("category")
    )


def can_open(person: Person, form: Form) -> bool:
    return visible_forms(person).filter(pk=form.pk).exists()


def search(person: Person, query: str) -> QuerySet[Form]:
    qs = visible_forms(person)
    for word in (query or "").split():
        key = search_key(word)
        if key:
            qs = qs.filter(search_text__contains=key)
    return qs.order_by("title")


def popular(person: Person, limit: int = 8) -> list[Form]:
    since = timezone.now() - timedelta(days=90)
    return list(
        visible_forms(person)
        .annotate(n=Count("versions__submissions", filter=Q(versions__submissions__created_at__gte=since)))
        .order_by("-n", "title")[:limit]
    )


def my_units(person: Person) -> list[int]:
    from org.access import acting_positions

    return sorted({p.unit_id for p in acting_positions(person)})


def of_my_unit(person: Person) -> list[Form]:
    return list(visible_forms(person).filter(owner_unit_id__in=my_units(person)).order_by("title"))


def recent(person: Person, limit: int = 5) -> list[Form]:
    seen: list[int] = []
    for form_id in (
        Submission.objects.filter(submitter=person)
        .order_by("-created_at")
        .values_list("form_version__form_id", flat=True)[:50]
    ):
        if form_id not in seen:
            seen.append(form_id)
    forms = {f.pk: f for f in visible_forms(person).filter(pk__in=seen)}
    return [forms[i] for i in seen if i in forms][:limit]


def favorites(person: Person) -> list[Form]:
    ids = FormFavorite.objects.filter(person=person, removed_at__isnull=True).values("form_id")
    return list(visible_forms(person).filter(pk__in=ids).order_by("title"))


def toggle_favorite(person: Person, form: Form) -> bool:
    if not can_open(person, form):
        raise FormError("فرم پیدا نشد.")
    row = FormFavorite.objects.filter(person=person, form=form).first()
    if row is None:
        FormFavorite.objects.create(person=person, form=form)
        return True
    row.removed_at = None if row.removed_at else timezone.now()
    row.save(update_fields=["removed_at"])
    return row.removed_at is None


def grouped(forms: list[Form]) -> list[tuple[str, list[Form]]]:
    groups: dict[str, list[Form]] = {}
    for f in forms:
        groups.setdefault(f.category.name if f.category else "سایر", []).append(f)
    return sorted(groups.items())


# --- admin ------------------------------------------------------------------------------------------


def _need_builder(actor: Person) -> None:
    if not can(actor, "forms.build"):
        raise FormError("مدیریت فرم‌ها فقط برای ادمین است.")


def save_category(
    actor: Person,
    name: str,
    *,
    category: FormCategory | None = None,
    parent_id: int | None = None,
    sort_order: int = 0,
) -> FormCategory:
    _need_builder(actor)
    name = name.strip()[:120]
    if not name:
        raise FormError("نام دسته را بنویسید.")
    with transaction.atomic():
        if category is None:
            category = FormCategory.objects.create(name=name, parent_id=parent_id, sort_order=sort_order)
            log_event("form.category.created", actor=actor, obj=category, after={"name": name})
        else:
            before = snapshot(category, ["name", "parent_id", "sort_order"])
            category.name, category.parent_id, category.sort_order = name, parent_id, sort_order
            category.save()
            log_event(
                "form.category.updated",
                actor=actor,
                obj=category,
                before=before,
                after=snapshot(category, ["name", "parent_id", "sort_order"]),
            )
    return category


def toggle_category(actor: Person, category: FormCategory) -> None:
    _need_builder(actor)
    with transaction.atomic():
        before = {"status": category.status}
        category.status = "inactive" if category.status == "active" else "active"
        category.save(update_fields=["status", "updated_at"])
        log_event(
            "form.category.status",
            actor=actor,
            obj=category,
            before=before,
            after={"status": category.status},
        )


META_FIELDS = [
    "title",
    "description",
    "keywords",
    "category_id",
    "owner_unit_id",
    "confidentiality",
    "requires_approver_signature",
]


def refresh_search(form: Form) -> None:
    form.search_text = search_key(" ".join([form.title, form.keywords, form.description]))


def update_meta(actor: Person, form: Form, **fields: Any) -> Form:
    _need_builder(actor)
    if fields.get("confidentiality", form.confidentiality) not in Confidentiality.values:
        raise FormError("سطح محرمانگی نامعتبر است.")
    if not str(fields.get("title", form.title)).strip():
        raise FormError("عنوان فرم را بنویسید.")
    with transaction.atomic():
        before = snapshot(form, META_FIELDS)
        for key, value in fields.items():
            if key in META_FIELDS:
                setattr(form, key, value)
        form.title = form.title.strip()[:200]
        refresh_search(form)
        form.save()
        log_event(
            "form.meta.updated", actor=actor, obj=form, before=before, after=snapshot(form, META_FIELDS)
        )
    return form


def set_status(actor: Person, form: Form, status: str) -> None:
    """draft -> published needs a reviewed version (publishing itself is in forms.builder)."""
    _need_builder(actor)
    allowed: dict[str, set[str]] = {
        FormStatus.PUBLISHED: {FormStatus.ARCHIVED},
        FormStatus.ARCHIVED: {FormStatus.PUBLISHED},
        FormStatus.DRAFT: {FormStatus.ARCHIVED},
    }
    if status not in allowed.get(form.status, set()):
        raise FormError("این تغییر وضعیت مجاز نیست.")
    if status == FormStatus.PUBLISHED and (form.current_version_id is None or form.needs_review):
        raise FormError("پیش از انتشار، فرم باید در فرم‌ساز بازبینی و منتشر شود.")
    with transaction.atomic():
        before = {"status": form.status}
        form.status = status
        form.save(update_fields=["status", "updated_at"])
        log_event("form.status", actor=actor, obj=form, before=before, after={"status": status})


def set_visibility(actor: Person, form: Form, target_type: str, target_id: int, on: bool = True) -> None:
    _need_builder(actor)
    if target_type not in VisibilityTarget.values:
        raise FormError("نوع دسترسی نامعتبر است.")
    with transaction.atomic():
        row = FormVisibility.objects.filter(
            form=form, target_type=target_type, target_id=target_id, removed_at__isnull=True
        ).first()
        if on and row is None:
            FormVisibility.objects.create(form=form, target_type=target_type, target_id=target_id)
        elif not on and row is not None:
            row.removed_at = timezone.now()
            row.save(update_fields=["removed_at"])
        else:
            return
        log_event(
            "form.visibility", actor=actor, obj=form, after={"target": f"{target_type}:{target_id}", "on": on}
        )


def set_flow(
    actor: Person, form: Form, steps: list[dict[str, Any]], default_to_direct_superior: bool
) -> FormFlow:
    _need_builder(actor)
    clean: list[dict[str, Any]] = []
    for step in steps:
        mode = step.get("mode", "approve")
        positions = sorted({int(p) for p in step.get("positions", [])})
        people = sorted({int(p) for p in step.get("people", [])})
        if mode not in ("approve", "seen") or not (positions or people):
            continue
        clean.append({"mode": mode, "positions": positions, "people": people})
    with transaction.atomic():
        flow, _ = FormFlow.objects.get_or_create(form=form)
        before = {"steps": flow.steps, "direct": flow.default_to_direct_superior}
        flow.steps, flow.default_to_direct_superior = clean, default_to_direct_superior
        flow.save()
        log_event(
            "form.flow.updated",
            actor=actor,
            obj=form,
            before=before,
            after={"steps": clean, "direct": default_to_direct_superior},
        )
    return flow


def visibility_rows(form: Form) -> list[dict[str, Any]]:
    from org.models import PermissionTemplate, Position, Unit

    names: dict[str, Any] = {
        "unit": dict(Unit.objects.values_list("id", "name")),
        "position": dict(Position.objects.values_list("id", "title")),
        "template": dict(PermissionTemplate.objects.values_list("id", "name")),
    }
    rows = []
    for v in form.visibility.filter(removed_at__isnull=True).order_by("id"):
        if v.target_type == "person":
            from chat.services import directory

            p = directory([v.target_id]).get(v.target_id)
            label = p.full_name if p else str(v.target_id)
        else:
            label = names[v.target_type].get(v.target_id, str(v.target_id))
        rows.append({"row": v, "label": label, "type": VisibilityTarget(v.target_type).label})
    return rows
