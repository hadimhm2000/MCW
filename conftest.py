"""Project-wide pytest fixtures and small factories."""

from __future__ import annotations

from typing import Any

import pytest

from identity.models import Person
from org.models import PermissionTemplate, Position, Unit


@pytest.fixture
def make_person(db: Any) -> Any:
    counter = {"n": 0}

    def _make(**kwargs: Any) -> Person:
        counter["n"] += 1
        defaults = {
            "employee_code": f"E{counter['n']:04d}",
            "first_name": "نام",
            "last_name": f"نمونه{counter['n']}",
            "phone": f"0912000{counter['n']:04d}",
        }
        defaults.update(kwargs)
        return Person.objects.create(**defaults)

    return _make


@pytest.fixture
def template(db: Any) -> PermissionTemplate:
    tpl, _ = PermissionTemplate.objects.get_or_create(
        code="executive", defaults={"name": "اجرایی", "base_scope": "self"}
    )
    return tpl


@pytest.fixture
def org_tree(db: Any, template: PermissionTemplate) -> dict[str, Any]:
    """board -> ceo -> manager -> (head_a -> worker_a), (head_b -> worker_b)."""
    from org import services

    unit = Unit.objects.create(name="سازمان", kind="board")
    t = template.pk
    board = services.create_position(
        actor=None, unit=unit, title="هیئت مدیره", level="ceo", template_id=t, parent=None, is_board=True
    )
    ceo = services.create_position(
        actor=None, unit=unit, title="مدیرعامل", level="ceo", template_id=t, parent=board
    )
    manager = services.create_position(
        actor=None, unit=unit, title="مدیر", level="manager", template_id=t, parent=ceo
    )
    head_a = services.create_position(
        actor=None, unit=unit, title="رئیس الف", level="head", template_id=t, parent=manager
    )
    head_b = services.create_position(
        actor=None, unit=unit, title="رئیس ب", level="head", template_id=t, parent=manager
    )
    worker_a = services.create_position(
        actor=None, unit=unit, title="اپراتور الف", level="staff", template_id=t, parent=head_a
    )
    worker_b = services.create_position(
        actor=None, unit=unit, title="اپراتور ب", level="staff", template_id=t, parent=head_b
    )
    return {
        "unit": unit,
        "board": board,
        "ceo": ceo,
        "manager": manager,
        "head_a": head_a,
        "head_b": head_b,
        "worker_a": worker_a,
        "worker_b": worker_b,
    }


def paths_of(position: Position) -> set[tuple[int, int]]:
    from org.models import PositionPath

    return set(PositionPath.objects.filter(descendant=position).values_list("ancestor_id", "depth"))


@pytest.fixture
def login_as(client: Any) -> Any:
    """Log a person in by creating a real login session and setting its cookie."""
    from identity.models import LoginSession
    from identity.sessions import SESSION_COOKIE, hash_key, new_session_key

    def _login(person: Person, **session_fields: Any) -> Any:
        key = new_session_key()
        LoginSession.objects.create(person=person, key_hash=hash_key(key), **session_fields)
        client.cookies[SESSION_COOKIE] = key
        return client

    return _login


@pytest.fixture
def admin_person(org_tree: dict[str, Any], make_person: Any) -> Any:
    from org import services

    tpl = PermissionTemplate.objects.get(code="admin")
    pos = services.create_position(
        actor=None,
        unit=org_tree["unit"],
        title="ادمین سیستم",
        level="expert",
        template_id=tpl.pk,
        parent=org_tree["ceo"],
    )
    person = make_person()
    pos.assignments.create(person=person)
    return person


@pytest.fixture(autouse=True)
def _reset_setup_cache() -> Any:
    from core.setup import reset_cache

    reset_cache()
    yield
    reset_cache()


@pytest.fixture(autouse=True)
def _requests_run_as_app_role(monkeypatch: Any) -> None:
    """Test-client requests use the non-owner app role, exactly like production.

    The test database connection is the table owner, which RLS does not filter. Without
    this, a join that RLS empties in production (a person outside the viewer's scope)
    would pass every view test.
    """
    from django.conf import settings
    from django.db import connection

    from core import middleware
    from core.rls import rls_context

    def call(self: Any, request: Any) -> Any:
        if request.path in self.exempt_paths:
            return self.get_response(request)
        with rls_context(None):
            with connection.cursor() as cur:
                cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
            try:
                return self.get_response(request)
            finally:
                with connection.cursor() as cur:
                    cur.execute("RESET ROLE")

    monkeypatch.setattr(middleware.RlsTransactionMiddleware, "__call__", call)
