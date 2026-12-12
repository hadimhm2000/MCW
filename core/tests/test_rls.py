"""Row-Level Security: proven with raw SQL through the app role (not the table owner)."""

from contextlib import contextmanager

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.db.utils import DatabaseError

from org.models import PermissionTemplate, Shift

pytestmark = pytest.mark.django_db


@contextmanager
def as_app(person_id=None, system=False):
    """Run raw SQL exactly like the app connection: app role + transaction-local person."""
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        cur.execute(
            "SELECT set_config('app.person_id', %s, true)", ["" if person_id is None else str(person_id)]
        )
        cur.execute("SELECT set_config('app.system', %s, true)", ["on" if system else "off"])
        yield cur


def visible_person_ids(person_id):
    with as_app(person_id) as cur:
        cur.execute("SELECT id FROM persons")
        return {r[0] for r in cur.fetchall()}


@pytest.fixture
def staffed(org_tree, make_person):
    """One person per position; workers and head_a share shift A, worker_b is on shift B."""
    t = org_tree
    shift_a, shift_b = Shift.objects.create(name="الف"), Shift.objects.create(name="ب")
    tpl = {
        c: PermissionTemplate.objects.get(code=c)
        for c in ("executive", "supervisor", "head", "admin", "upstream")
    }
    people = {}
    for key, code, shift in (
        ("ceo", "upstream", None),
        ("manager", "head", None),
        ("head_a", "supervisor", shift_a),
        ("head_b", "head", shift_b),
        ("worker_a", "executive", shift_a),
        ("worker_b", "executive", shift_b),
    ):
        t[key].template = tpl[code]
        t[key].save()
        person = make_person(shift=shift)
        t[key].assignments.create(person=person)
        people[key] = person
    # a second worker under head_a but on another shift
    people["worker_a2"] = make_person(shift=shift_b)
    t["worker_a"].assignments.create(person=people["worker_a2"])
    admin_unit_pos = t["ceo"]
    people["admin"] = make_person()
    from org import services

    admin_pos = services.create_position(
        actor=None,
        unit=t["unit"],
        title="ادمین",
        level="expert",
        template_id=tpl["admin"].pk,
        parent=admin_unit_pos,
    )
    admin_pos.assignments.create(person=people["admin"])
    return people


def test_app_role_is_not_owner_and_cannot_bypass():
    with as_app() as cur:
        cur.execute("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        user, is_super, bypass = cur.fetchone()
        cur.execute("SELECT tableowner FROM pg_tables WHERE tablename = 'persons'")
        owner = cur.fetchone()[0]
    assert user == settings.DB_APP_ROLE and not is_super and not bypass and owner != user


def test_executive_sees_only_self_even_with_raw_sql(staffed):
    worker = staffed["worker_a"]
    assert visible_person_ids(worker.pk) == {worker.pk}
    with as_app(worker.pk) as cur:
        cur.execute("SELECT count(*) FROM persons WHERE id <> %s", [worker.pk])
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM person_positions WHERE person_id <> %s", [worker.pk])
        assert cur.fetchone()[0] == 0
        # trying to read another row by id returns nothing
        cur.execute("SELECT phone FROM persons WHERE id = %s", [staffed["worker_b"].pk])
        assert cur.fetchall() == []


def test_unauthenticated_sees_nothing(staffed):
    assert visible_person_ids(None) == set()
    with as_app(None) as cur:
        cur.execute("SELECT count(*) FROM positions")
        assert cur.fetchone()[0] == 0


def test_supervisor_sees_only_own_branch_and_shift(staffed):
    s = staffed
    seen = visible_person_ids(s["head_a"].pk)
    assert seen == {s["head_a"].pk, s["worker_a"].pk}  # worker_a2 is on another shift, branch B is not his


def test_head_sees_whole_branch(staffed):
    s = staffed
    seen = visible_person_ids(s["manager"].pk)  # manager post uses the head template (branch scope)
    assert {s["head_a"].pk, s["head_b"].pk, s["worker_a"].pk, s["worker_a2"].pk, s["worker_b"].pk} <= seen
    assert s["ceo"].pk not in seen and s["admin"].pk not in seen


def test_admin_scope_follows_template(staffed):
    s = staffed
    all_ids = {p.pk for p in s.values()}
    assert visible_person_ids(s["admin"].pk) >= all_ids
    assert visible_person_ids(s["ceo"].pk) >= all_ids  # upstream template: scope all


def test_scope_override_by_admin(staffed):
    worker = staffed["worker_b"]
    worker.scope_override = "all"
    worker.save()
    assert len(visible_person_ids(worker.pk)) > 1


def test_directory_is_visible_to_colleagues_but_hides_chain_phones(staffed):
    s = staffed
    s["worker_b"].phone_visibility = "chain"
    s["worker_b"].save()
    with as_app(s["worker_a"].pk) as cur:
        cur.execute("SELECT id, phone FROM person_directory")
        rows = dict(cur.fetchall())
    assert s["worker_b"].pk in rows and rows[s["worker_b"].pk] == ""
    assert rows[s["head_a"].pk] != ""


def test_app_role_cannot_hard_delete(staffed):
    with pytest.raises(DatabaseError), as_app(system=True) as cur:
        cur.execute("DELETE FROM persons WHERE id = %s", [staffed["worker_a"].pk])


def test_executive_cannot_edit_positions(staffed, org_tree):
    with pytest.raises(DatabaseError), as_app(staffed["worker_a"].pk) as cur:
        cur.execute("UPDATE positions SET title = 'x' WHERE id = %s", [org_tree["worker_a"].pk])
