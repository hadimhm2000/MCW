"""Edit role page and the 5-step "new role" wizard (step 1.9)."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any
from urllib.parse import quote

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.jalali import parse_user_date
from core.permissions import require_permission
from core.pwa_views import HOME_LINKS
from core.rls import system_context
from core.text import search_key
from identity.models import Person
from org import roles, services
from org.models import Delegation, PermissionTemplate, Position, PositionLevel
from org.services import OrgError

KEY = "kh_new_role"
STEPS = [(1, "عنوان و سطح"), (2, "بالادست"), (3, "قالب و وظایف"), (4, "افراد"), (5, "پیش‌نمایش")]


def _lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _codes(text: str) -> list[str]:
    return [c.strip() for c in (text or "").replace("،", ",").split(",") if c.strip()]


def _post_label(p: Position) -> str:
    parent = p.parent_position.title if p.parent_position_id and p.parent_position else ""
    return f"{p.title} — {parent}" if parent else p.title


def _active_posts(exclude: set[int] | None = None) -> list[Position]:
    qs = Position.objects.filter(status="active", deleted_at__isnull=True).select_related("parent_position")
    return [p for p in qs.order_by("title", "id") if not exclude or p.pk not in exclude]


def _search_posts(query: str, limit: int = 30) -> list[Position]:
    key = search_key(query)
    if not key:
        return []
    return [p for p in _active_posts() if key in search_key(p.title)][:limit]


def _home_preview(template: PermissionTemplate | None) -> list[str]:
    if template is None:
        return []
    perms = roles.template_permissions(template)
    return [label for perm, _name, _icon, label in HOME_LINKS if perm is None or perm in perms]


# --- edit role -------------------------------------------------------------------------------


class RoleForm(forms.Form):
    title = forms.CharField(label="عنوان پست", max_length=200)
    level = forms.ChoiceField(label="سطح", choices=PositionLevel.choices)
    parent = forms.TypedChoiceField(label="بالادست", coerce=int, required=False, empty_value=None)
    template = forms.TypedChoiceField(label="قالب دسترسی", coerce=int)
    duties = forms.CharField(
        label="وظایف کلی (هر خط یک وظیفه)", widget=forms.Textarea(attrs={"rows": 5}), required=False
    )
    home_buttons = forms.CharField(
        label="دکمه‌های صفحه اصلی", required=False, help_text="کد نوع درخواست‌ها، جدا با ویرگول"
    )
    is_shift_position = forms.BooleanField(label="این پست تحویل شیفت دارد", required=False)
    is_complete = forms.BooleanField(label="اطلاعات این پست کامل است", required=False)

    def __init__(self, *args: Any, position: Position, actor: Person, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        blocked = services.descendant_ids(position) | {position.pk}
        parent_field: Any = self.fields["parent"]
        parent_field.choices = [("", "—")] + [(p.pk, _post_label(p)) for p in _active_posts(blocked)]
        if position.is_board:
            parent_field.disabled = True
        template_field: Any = self.fields["template"]
        template_field.choices = [
            (t.pk, t.name if ok or t.pk == position.template_id else f"{t.name} (بیش از دسترسی شما)")
            for t, ok in roles.allowed_templates(actor)
        ]


@require_permission("org.edit")
def edit_role(request: HttpRequest, position_id: int) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    position = get_object_or_404(
        Position.objects.select_related("template", "parent_position"), pk=position_id
    )
    action = request.POST.get("action", "save") if request.method == "POST" else ""
    if action in ("deactivate", "reactivate"):
        try:
            if action == "deactivate":
                services.deactivate_position(actor=actor, position=position)
                messages.success(request, "پست غیرفعال شد (حذف نمی‌شود و سابقه‌اش می‌ماند).")
            else:
                roles.reactivate_role(actor=actor, position=position)
                messages.success(request, "پست دوباره فعال شد.")
        except OrgError as exc:
            messages.error(request, str(exc))
        return redirect("org_role_edit", position_id=position.pk)
    if action in ("delegate", "revoke"):
        _handle_delegation(request, actor, position, action)
        return redirect("org_role_edit", position_id=position.pk)

    initial = {
        "title": position.title,
        "level": position.level,
        "parent": position.parent_position_id,
        "template": position.template_id,
        "duties": "\n".join(roles.active_duties(position)),
        "home_buttons": ", ".join(position.home_buttons or []),
        "is_shift_position": position.is_shift_position,
        "is_complete": position.is_complete,
    }
    form = RoleForm(request.POST or None, initial=initial, position=position, actor=actor)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            roles.edit_role(
                actor=actor,
                position=position,
                data=roles.RoleEdit(
                    title=d["title"],
                    level=d["level"],
                    parent_id=position.parent_position_id if position.is_board else d["parent"],
                    template_id=d["template"],
                    duties=_lines(d["duties"]),
                    home_buttons=_codes(d["home_buttons"]),
                    is_shift_position=d["is_shift_position"],
                    is_complete=d["is_complete"],
                ),
            )
        except OrgError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "تغییرات پست ذخیره شد.")
            return redirect("org_role_edit", position_id=position.pk)
    delegations = Delegation.objects.filter(
        position=position, revoked_at__isnull=True, to_at__gt=timezone.now()
    )
    with system_context():
        delegation_rows = [
            {"id": d.pk, "name": d.delegate_person.full_name, "from_at": d.from_at, "to_at": d.to_at}
            for d in delegations.select_related("delegate_person")
        ]
    return render(
        request,
        "org/role_edit.html",
        {"form": form, "position": position, "delegations": delegation_rows, "nav": "home"},
    )


def _handle_delegation(request: HttpRequest, actor: Person, position: Position, action: str) -> None:
    try:
        if action == "revoke":
            delegation = get_object_or_404(
                Delegation, pk=request.POST.get("delegation_id"), position=position
            )
            roles.revoke_delegation(actor=actor, delegation=delegation)
            messages.success(request, "جانشینی لغو شد.")
            return
        code = request.POST.get("employee_code", "").strip()
        with system_context():
            delegate = Person.objects.filter(employee_code=code, deleted_at__isnull=True).first()
        if delegate is None:
            raise OrgError("فردی با این کد پرسنلی پیدا نشد.")
        tz = timezone.get_current_timezone()
        start = parse_user_date(request.POST.get("from_date", ""))
        end = parse_user_date(request.POST.get("to_date", ""))
        roles.set_delegation(
            actor=actor,
            position=position,
            delegate=delegate,
            from_at=datetime.combine(start, time.min, tzinfo=tz),
            to_at=datetime.combine(end + timedelta(days=1), time.min, tzinfo=tz),
        )
        messages.success(request, "جانشین ثبت شد.")
    except (OrgError, ValueError) as exc:
        messages.error(request, str(exc))


# --- new role wizard ------------------------------------------------------------------------------


class TitleForm(forms.Form):
    title = forms.CharField(label="عنوان", max_length=200)
    level = forms.ChoiceField(label="سطح", choices=PositionLevel.choices)
    new_branch = forms.BooleanField(label="این پست شاخه تازه‌ای می‌سازد (زیرشاخه)", required=False)
    is_shift_position = forms.BooleanField(label="این پست تحویل شیفت دارد", required=False)


class UpstreamForm(forms.Form):
    title = forms.CharField(label="عنوان", max_length=200)
    level = forms.ChoiceField(label="سطح", choices=PositionLevel.choices, initial=PositionLevel.HEAD)


def _state(request: HttpRequest) -> dict[str, Any]:
    return dict(request.session.get(KEY) or {})


def _save(request: HttpRequest, state: dict[str, Any]) -> None:
    request.session[KEY] = state


def _goto(step: int) -> HttpResponse:
    return redirect(f"/org/positions/new/?step={step}")


@require_permission("org.edit")
def new_role(request: HttpRequest) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    if request.method == "GET" and "step" not in request.GET:
        state: dict[str, Any] = {"new_ups": []}
        parent_id = request.GET.get("parent", "")
        if parent_id.isdigit() and Position.objects.filter(pk=int(parent_id), status="active").exists():
            state["parent_id"] = int(parent_id)
        state["new_branch"] = request.GET.get("branch") == "1"
        _save(request, state)
        return _goto(1)
    state = _state(request)
    if not state:
        return redirect("org_role_new")
    step = int(request.GET.get("step", "1")) if request.GET.get("step", "1").isdigit() else 1
    ctx: dict[str, Any] = {"steps": STEPS, "step": step, "state": state, "nav": "home"}

    if step > 1 and not state.get("title"):
        return _goto(1)
    if step > 2 and not state.get("parent_id"):
        return _goto(2)

    if step == 1:
        form = TitleForm(
            request.POST or None,
            initial={
                "title": state.get("title", ""),
                "level": state.get("level", PositionLevel.STAFF),
                "new_branch": state.get("new_branch", False),
                "is_shift_position": state.get("is_shift_position", False),
            },
        )
        if request.method == "POST" and form.is_valid():
            state.update({k: form.cleaned_data[k] for k in ("level", "new_branch", "is_shift_position")})
            state["title"] = form.cleaned_data["title"].strip()
            _save(request, state)
            return _goto(2)
        ctx["form"] = form
        return render(request, "org/role_new.html", ctx)

    if step == 2:
        return _upstream_step(request, state, ctx)

    if step == 3:
        copy_from = request.GET.get("copy")
        if copy_from and copy_from.isdigit():
            source = Position.objects.filter(pk=int(copy_from)).first()
            if source is not None:
                state.update(
                    template_id=source.template_id,
                    duties="\n".join(roles.active_duties(source)),
                    home_buttons=list(source.home_buttons or []),
                    copied_from=source.title,
                )
                _save(request, state)
        if request.method == "POST":
            tpl_id = request.POST.get("template", "")
            state["duties"] = request.POST.get("duties", "")
            state["home_buttons"] = _codes(request.POST.get("home_buttons", ""))
            if tpl_id.isdigit():
                try:
                    roles.check_ceiling(
                        actor, PermissionTemplate.objects.get(pk=int(tpl_id), status="active")
                    )
                except (OrgError, PermissionTemplate.DoesNotExist) as exc:
                    messages.error(request, str(exc) if isinstance(exc, OrgError) else "قالب پیدا نشد.")
                    _save(request, state)
                    return _goto(3)
                state["template_id"] = int(tpl_id)
                _save(request, state)
                return _goto(4)
            messages.error(request, "قالب دسترسی را انتخاب کنید.")
            _save(request, state)
            return _goto(3)
        ctx.update(
            templates=roles.allowed_templates(actor),
            similar=_search_posts(request.GET.get("q", "")) if request.GET.get("q") else [],
            q=request.GET.get("q", ""),
        )
        return render(request, "org/role_new.html", ctx)

    if step > 3 and not state.get("template_id"):
        return _goto(3)

    if step == 4:
        if request.method == "POST":
            ids = (
                []
                if request.POST.get("later")
                else [int(i) for i in request.POST.getlist("people") if i.isdigit()]
            )
            state["person_ids"] = ids
            _save(request, state)
            return _goto(5)
        with system_context():
            people = list(
                Person.objects.filter(status="active", deleted_at__isnull=True)
                .order_by("last_name", "first_name")
                .values("id", "first_name", "last_name", "employee_code")
            )
        ctx["people"] = people
        return render(request, "org/role_new.html", ctx)

    # step 5: preview and save
    anchor = Position.objects.filter(pk=state["parent_id"]).first()
    template = PermissionTemplate.objects.filter(pk=state["template_id"]).first()
    if request.method == "POST":
        spec = roles.NewRole(
            title=state["title"],
            level=state["level"],
            parent_id=state["parent_id"],
            new_branch=bool(state.get("new_branch")),
            template_id=state["template_id"],
            duties=_lines(state.get("duties", "")),
            home_buttons=list(state.get("home_buttons", [])),
            is_shift_position=bool(state.get("is_shift_position")),
            person_ids=list(state.get("person_ids", [])),
            new_upstreams=[roles.NewUpstream(u["title"], u["level"]) for u in state.get("new_ups", [])],
        )
        try:
            created = roles.create_role(actor=actor, spec=spec)
        except OrgError as exc:
            messages.error(request, f"هیچ پستی ساخته نشد: {exc}")
            return _goto(5)
        request.session.pop(KEY, None)
        messages.success(request, f"{len(created)} پست ساخته شد.")
        return redirect("/org/?edit=1")
    with system_context():
        names = list(
            Person.objects.filter(pk__in=state.get("person_ids", [])).values_list("first_name", "last_name")
        )
    ctx.update(
        anchor=anchor,
        template=template,
        chain=list(reversed(state.get("new_ups", []))),
        duties=_lines(state.get("duties", "")),
        home_preview=_home_preview(template),
        home_buttons=state.get("home_buttons", []),
        people_names=[f"{f} {last}" for f, last in names],
    )
    return render(request, "org/role_new.html", ctx)


def _upstream_step(request: HttpRequest, state: dict[str, Any], ctx: dict[str, Any]) -> HttpResponse:
    """Choose the direct upstream, or create it (and its upstream) in place: at most 2 levels."""
    new_ups: list[dict[str, str]] = state.setdefault("new_ups", [])
    query = request.GET.get("q", "").strip()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "pick" and request.POST.get("parent_id", "").isdigit():
            state["parent_id"] = int(request.POST["parent_id"])
            _save(request, state)
            return _goto(3)
        if action == "create_up":
            if len(new_ups) >= roles.MAX_NEW_UPSTREAMS:
                messages.error(request, "حداکثر دو سطح بالادست تازه را می‌توان همزمان ساخت.")
            else:
                new_ups.append(
                    {
                        "title": request.POST.get("title", "").strip() or "پست تازه",
                        "level": PositionLevel.HEAD,
                    }
                )
                state.pop("parent_id", None)
                _save(request, state)
            return _goto(2)
        if action == "update_up" and new_ups:
            form = UpstreamForm(request.POST)
            if form.is_valid():
                new_ups[-1] = {
                    "title": form.cleaned_data["title"].strip(),
                    "level": form.cleaned_data["level"],
                }
                _save(request, state)
            return redirect(f"/org/positions/new/?step=2&q={quote(new_ups[-1]['title'])}")
        if action == "drop_up" and new_ups:
            new_ups.pop()
            state.pop("parent_id", None)
            _save(request, state)
            return _goto(2)
    current = new_ups[-1] if new_ups else None
    results = _search_posts(query) if query else []
    selected = Position.objects.filter(pk=state.get("parent_id") or 0).first()
    ctx.update(
        q=query,
        results=results,
        not_found=bool(query) and not results,
        selected=selected,
        new_ups=new_ups,
        current_up=current,
        up_form=UpstreamForm(initial=current) if current else None,
        can_add_up=len(new_ups) < roles.MAX_NEW_UPSTREAMS,
        choosing_for=current["title"] if current else state.get("title"),
    )
    return render(request, "org/role_new.html", ctx)
