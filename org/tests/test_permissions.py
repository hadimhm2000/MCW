"""Permission system: default deny, templates, overrides, view declarations."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from core.permissions import require_permission, view_declares_access
from org import access
from org.models import Permission, PermissionTemplate, PersonPermissionOverride
from org.permissions_catalog import PERMISSIONS, TEMPLATES

pytestmark = pytest.mark.django_db


def _assign(person, position):
    position.assignments.create(person=person)
    access.clear_cache(person)


def test_seeded_system_data():
    assert Permission.objects.count() == len(PERMISSIONS)
    assert set(PermissionTemplate.objects.filter(is_system=True).values_list("code", flat=True)) == set(
        TEMPLATES
    )


def test_deny_by_default(make_person):
    person = make_person()
    assert access.effective_permissions(person) == frozenset()
    assert not access.can(person, "request.create")
    assert not access.can(None, "request.create")


def test_each_template_gets_exactly_its_permissions(org_tree, make_person):
    for code, (_name, scope, keys) in TEMPLATES.items():
        tpl = PermissionTemplate.objects.get(code=code)
        org_tree["worker_a"].template = tpl
        org_tree["worker_a"].save()
        person = make_person()
        _assign(person, org_tree["worker_a"])
        assert access.effective_permissions(person) == frozenset(keys), code
        assert access.effective_scope(person) == scope
        org_tree["worker_a"].assignments.update(ends_on=timezone.localdate() - timedelta(days=1))


def test_inactive_person_has_nothing(org_tree, make_person):
    person = make_person(status="inactive")
    _assign(person, org_tree["worker_a"])
    assert not access.can(person, "org.view")


def test_revocation_wins_over_grant(org_tree, make_person):
    person = make_person()
    _assign(person, org_tree["worker_a"])
    perm = Permission.objects.get(key="report.unit")
    PersonPermissionOverride.objects.create(person=person, permission=perm, effect="grant", reason="test")
    access.clear_cache(person)
    assert access.can(person, "report.unit")
    PersonPermissionOverride.objects.create(person=person, permission=perm, effect="revoke", reason="test")
    access.clear_cache(person)
    assert not access.can(person, "report.unit")
    # revoking a template permission works too
    own = Permission.objects.get(key="request.create")
    PersonPermissionOverride.objects.create(person=person, permission=own, effect="revoke", reason="test")
    access.clear_cache(person)
    assert not access.can(person, "request.create")


def test_expired_grant_stops_working(org_tree, make_person):
    person = make_person()
    _assign(person, org_tree["worker_a"])
    perm = Permission.objects.get(key="report.unit")
    PersonPermissionOverride.objects.create(
        person=person,
        permission=perm,
        effect="grant",
        reason="temp",
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    access.clear_cache(person)
    assert not access.can(person, "report.unit")


def test_delegation_gives_position_permissions(org_tree, make_person):
    head_tpl = PermissionTemplate.objects.get(code="head")
    org_tree["head_a"].template = head_tpl
    org_tree["head_a"].save()
    boss, deputy = make_person(), make_person()
    _assign(boss, org_tree["head_a"])
    org_tree["head_a"].delegations.create(
        delegate_person=deputy,
        from_at=timezone.now() - timedelta(hours=1),
        to_at=timezone.now() + timedelta(days=1),
        set_by=boss,
    )
    assert access.can(deputy, "print.official")


def test_decorator_denies_with_safe_message(org_tree, make_person):
    @require_permission("org.edit")
    def view(request):
        return HttpResponse("ok")

    rf = RequestFactory()
    request = rf.post("/x")
    request.person = make_person()
    with pytest.raises(PermissionDenied) as exc:
        view(request)
    assert "دسترسی" in str(exc.value)
    anonymous = rf.get("/x")
    anonymous.person = None
    assert view(anonymous).status_code == 302  # to the login page


def _walk(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p.callback


def test_every_view_declares_access():
    missing = [route for route, view in _walk(get_resolver().url_patterns) if not view_declares_access(view)]
    assert missing == [], f"Views without a permission declaration: {missing}"


def test_seed_command_is_idempotent():
    from django.core.management import call_command

    from org.models import TemplatePermission

    before = TemplatePermission.objects.count()
    call_command("seed_permissions")
    call_command("seed_permissions")
    assert TemplatePermission.objects.count() == before
