"""Step 1.9: role editing, new-role wizard, ceiling, loops, rollback, deactivation, delegation."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from core.models import ActivityEvent
from org import roles, services
from org.models import (
    Delegation,
    PermissionTemplate,
    PersonPosition,
    Position,
    PositionDuty,
    PositionPath,
    Unit,
)
from org.services import OrgError

pytestmark = pytest.mark.django_db


def _tpl(code: str) -> PermissionTemplate:
    return PermissionTemplate.objects.get(code=code)


@pytest.fixture
def ceo_person(org_tree: dict[str, Any], make_person: Any) -> Any:
    from core.setup import _ceo_template

    ceo_post = org_tree["ceo"]
    ceo_post.template = _ceo_template()
    ceo_post.save()
    person = make_person()
    PersonPosition.objects.create(person=person, position=ceo_post)
    return person


def _edit(position: Position, **overrides: Any) -> roles.RoleEdit:
    data: dict[str, Any] = {
        "title": position.title,
        "level": position.level,
        "parent_id": position.parent_position_id,
        "template_id": position.template_id,
        "duties": roles.active_duties(position),
        "home_buttons": list(position.home_buttons),
        "is_shift_position": position.is_shift_position,
        "is_complete": position.is_complete,
    }
    data.update(overrides)
    return roles.RoleEdit(**data)


# --- loops and ceiling -----------------------------------------------------------------------


def test_edit_rejects_loop(org_tree, admin_person):
    manager = org_tree["manager"]
    with pytest.raises(OrgError, match="حلقه"):
        roles.edit_role(
            actor=admin_person, position=manager, data=_edit(manager, parent_id=org_tree["worker_a"].pk)
        )
    manager.refresh_from_db()
    assert manager.parent_position_id == org_tree["ceo"].pk


def test_edit_moves_and_audits(org_tree, admin_person):
    worker = org_tree["worker_a"]
    roles.edit_role(
        actor=admin_person,
        position=worker,
        data=_edit(
            worker, title="اپراتور ارشد", parent_id=org_tree["head_b"].pk, duties=["بازدید روزانه", "گزارش"]
        ),
    )
    worker.refresh_from_db()
    assert worker.title == "اپراتور ارشد" and worker.parent_position_id == org_tree["head_b"].pk
    assert PositionPath.objects.filter(ancestor=org_tree["head_b"], descendant=worker).exists()
    assert not PositionPath.objects.filter(ancestor=org_tree["head_a"], descendant=worker).exists()
    actions = set(ActivityEvent.objects.filter(object_id=str(worker.pk)).values_list("action", flat=True))
    assert {"position.moved", "position.updated", "position.duties_changed"} <= actions
    updated = ActivityEvent.objects.filter(action="position.updated", object_id=str(worker.pk)).latest("id")
    assert updated.before["title"] == "اپراتور الف" and updated.after["title"] == "اپراتور ارشد"
    assert updated.actor_id == admin_person.pk
    # Removing a duty makes it inactive, never deletes it.
    roles.edit_role(actor=admin_person, position=worker, data=_edit(worker, duties=["گزارش"]))
    assert PositionDuty.objects.filter(position=worker).count() == 2
    assert roles.active_duties(worker) == ["گزارش"]


def test_ceiling_blocks_more_than_own_permissions(org_tree, ceo_person):
    worker = org_tree["worker_a"]
    # The CEO (upstream + extras) does not hold "request.approve", so cannot give the head template.
    with pytest.raises(OrgError, match="سقف دسترسی"):
        roles.edit_role(actor=ceo_person, position=worker, data=_edit(worker, template_id=_tpl("head").pk))
    # Sensitive permissions only by the admin.
    with pytest.raises(OrgError, match="حساس"):
        roles.check_ceiling(ceo_person, _tpl("admin"))
    allowed = {t.code: ok for t, ok in roles.allowed_templates(ceo_person)}
    assert allowed["admin"] is False and allowed["head"] is False
    # A template inside the CEO's own permissions is fine.
    basic = PermissionTemplate.objects.create(code="viewer", name="بیننده", base_scope="self")
    roles.edit_role(actor=ceo_person, position=worker, data=_edit(worker, template_id=basic.pk))


def test_admin_is_not_limited_by_ceiling(org_tree, admin_person):
    roles.check_ceiling(admin_person, _tpl("manager"))
    roles.check_ceiling(admin_person, _tpl("admin"))


# --- new role ---------------------------------------------------------------------------------


def test_create_role_with_two_new_upstreams(org_tree, admin_person, make_person):
    person = make_person()
    created = roles.create_role(
        actor=admin_person,
        spec=roles.NewRole(
            title="سرپرست شیفت نگهداری",
            level="supervisor",
            parent_id=org_tree["manager"].pk,
            template_id=_tpl("supervisor").pk,
            duties=["تحویل شیفت"],
            person_ids=[person.pk],
            new_upstreams=[
                roles.NewUpstream("رئیس شیفت‌های نگهداری", "head"),
                roles.NewUpstream("معاون فنی", "manager"),
            ],
        ),
    )
    top, middle, role = created
    assert [p.title for p in created] == ["معاون فنی", "رئیس شیفت‌های نگهداری", "سرپرست شیفت نگهداری"]
    assert top.parent_position_id == org_tree["manager"].pk and middle.parent_position_id == top.pk
    assert role.parent_position_id == middle.pk
    assert not top.is_complete and not middle.is_complete and role.is_complete
    assert PersonPosition.objects.get(person=person).position == role
    assert ActivityEvent.objects.filter(action="position.created").count() >= 3


def test_failed_create_rolls_back_every_post(org_tree, admin_person, make_person):
    inactive = make_person(status="inactive")
    before = Position.objects.count(), Unit.objects.count(), ActivityEvent.objects.count()
    with pytest.raises(OrgError):
        roles.create_role(
            actor=admin_person,
            spec=roles.NewRole(
                title="نقش",
                level="staff",
                parent_id=org_tree["manager"].pk,
                new_branch=True,
                template_id=_tpl("executive").pk,
                person_ids=[inactive.pk],  # fails after both posts were created
                new_upstreams=[roles.NewUpstream("بالادست تازه", "head")],
            ),
        )
    assert (Position.objects.count(), Unit.objects.count(), ActivityEvent.objects.count()) == before


def test_more_than_two_new_upstreams_is_refused(org_tree, admin_person):
    ups = [roles.NewUpstream(f"ب{i}", "head") for i in range(3)]
    with pytest.raises(OrgError, match="دو سطح"):
        roles.create_role(
            actor=admin_person,
            spec=roles.NewRole(
                title="x",
                level="staff",
                parent_id=org_tree["ceo"].pk,
                template_id=_tpl("executive").pk,
                new_upstreams=ups,
            ),
        )


def test_deactivation_instead_of_deletion(org_tree, admin_person, make_person):
    worker = org_tree["worker_b"]
    holder = make_person()
    PersonPosition.objects.create(person=holder, position=worker)
    with pytest.raises(OrgError):
        services.deactivate_position(actor=admin_person, position=worker)
    with pytest.raises(RuntimeError):
        worker.delete()
    PersonPosition.objects.filter(person=holder).update(ends_on=timezone.localdate() - timedelta(days=1))
    services.deactivate_position(actor=admin_person, position=worker)
    worker.refresh_from_db()
    assert worker.status == "inactive" and Position.objects.filter(pk=worker.pk).exists()
    assert ActivityEvent.objects.filter(action="position.deactivated", object_id=str(worker.pk)).exists()
    roles.reactivate_role(actor=admin_person, position=worker)
    worker.refresh_from_db()
    assert worker.is_active


# --- multi-post and delegation (section 3.7) ---------------------------------------------------------


def test_multi_post_first_is_primary(org_tree, admin_person, make_person):
    person = make_person()
    first = roles.assign_person(actor=admin_person, person_id=person.pk, position=org_tree["head_a"])
    second = roles.assign_person(actor=admin_person, person_id=person.pk, position=org_tree["head_b"])
    assert first.is_primary and not second.is_primary
    with pytest.raises(OrgError):
        roles.assign_person(actor=admin_person, person_id=person.pk, position=org_tree["head_b"])


def test_delegation_rules_and_routing(org_tree, make_person):
    head = make_person()
    PersonPosition.objects.create(person=head, position=org_tree["head_a"])
    worker = make_person()
    PersonPosition.objects.create(person=worker, position=org_tree["worker_a"])
    substitute = make_person()
    now = timezone.now()
    # A plain worker cannot set a substitute for their post.
    with pytest.raises(OrgError):
        roles.set_delegation(
            actor=worker,
            position=org_tree["worker_a"],
            delegate=substitute,
            from_at=now,
            to_at=now + timedelta(days=2),
        )
    d = roles.set_delegation(
        actor=head,
        position=org_tree["head_a"],
        delegate=substitute,
        from_at=now - timedelta(hours=1),
        to_at=now + timedelta(days=2),
    )
    with pytest.raises(OrgError, match="جانشین دیگری"):
        roles.set_delegation(
            actor=head,
            position=org_tree["head_a"],
            delegate=worker,
            from_at=now,
            to_at=now + timedelta(days=1),
        )
    assert roles.responsible_people(org_tree["head_a"]) == [substitute]
    roles.revoke_delegation(actor=head, delegation=d)
    assert Delegation.objects.get(pk=d.pk).revoked_at is not None
    assert roles.responsible_people(org_tree["head_a"]) == [head]
    # No holder and no substitute: the work goes to the next upstream.
    assert roles.responsible_people(org_tree["worker_b"]) == []  # nobody up the chain either
    manager = make_person()
    PersonPosition.objects.create(person=manager, position=org_tree["manager"])
    assert roles.responsible_people(org_tree["worker_b"]) == [manager]


# --- views ------------------------------------------------------------------------------------------


def test_wizard_end_to_end_with_upstream_in_place(client, login_as, org_tree, admin_person):
    login_as(admin_person)
    client.get(f"/org/positions/new/?parent={org_tree['manager'].pk}")
    client.post("/org/positions/new/?step=1", {"title": "سرپرست شیفت کوره", "level": "supervisor"})
    page = client.get("/org/positions/new/?step=2&q=رئیس کوره")
    assert "در درخت پیدا نشد" in page.content.decode()
    client.post("/org/positions/new/?step=2", {"action": "create_up", "title": "رئیس کوره"})
    client.post(
        "/org/positions/new/?step=2", {"action": "update_up", "title": "رئیس کوره و پخت", "level": "head"}
    )
    client.post("/org/positions/new/?step=2", {"action": "pick", "parent_id": org_tree["manager"].pk})
    client.post(
        "/org/positions/new/?step=3", {"template": _tpl("supervisor").pk, "duties": "تحویل شیفت\nکنترل دما"}
    )
    client.post("/org/positions/new/?step=4", {"later": "1"})
    preview = client.get("/org/positions/new/?step=5").content.decode()
    assert "رئیس کوره و پخت (جدید)" in preview and "صفحه اصلی این نقش" in preview
    r = client.post("/org/positions/new/?step=5")
    assert r.status_code == 302
    role = Position.objects.get(title="سرپرست شیفت کوره")
    assert role.parent_position.title == "رئیس کوره و پخت" and not role.parent_position.is_complete
    assert roles.active_duties(role) == ["تحویل شیفت", "کنترل دما"]
    tree = client.get("/org/?edit=1").content.decode()
    assert "جدید" in tree and "ناقص" in tree


def test_edit_page_requires_org_edit(client, login_as, org_tree, make_person):
    worker = make_person()
    PersonPosition.objects.create(person=worker, position=org_tree["worker_a"])
    login_as(worker)
    assert client.get(f"/org/positions/{org_tree['worker_a'].pk}/edit/").status_code == 403
    assert client.get("/org/positions/new/").status_code == 403


def test_edit_page_saves_and_rejects_loop(client, login_as, org_tree, admin_person):
    login_as(admin_person)
    manager = org_tree["manager"]
    url = f"/org/positions/{manager.pk}/edit/"
    form = {
        "title": "مدیر کارخانه",
        "level": "manager",
        "parent": org_tree["worker_a"].pk,
        "template": manager.template_id,
        "duties": "",
        "home_buttons": "",
    }
    r = client.post(url, form)
    assert r.status_code == 200  # worker_a is not even offered (descendant), so the form is invalid
    form["parent"] = org_tree["ceo"].pk
    assert client.post(url, form).status_code == 302
    manager.refresh_from_db()
    assert manager.title == "مدیر کارخانه"
