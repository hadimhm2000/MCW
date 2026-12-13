"""Personal to-do list: private to its owner (RLS without a system bypass), soft delete, idempotent
on client_uuid, and its text never reaches the activity log."""

from __future__ import annotations

import uuid

import pytest
from django.db import transaction

from core import offline
from core.models import ActivityEvent
from core.tests.test_rls import as_app
from identity.models import Credential
from identity.pins import hash_pin
from work import todos
from work.models import PersonalTodo

pytestmark = pytest.mark.django_db
SECRET = "خرید دارو برای مادرم"


@pytest.fixture
def two(make_person):
    a, b = make_person(), make_person()
    for p in (a, b):
        Credential.objects.create(person=p, pin_hash=hash_pin("4826"))
    return a, b


def test_owner_adds_toggles_and_removes(two, login_as) -> None:
    a, _b = two
    client = login_as(a)
    assert client.get("/me/todo/").status_code == 200
    client.post("/me/todo/", {"text": f"  {SECRET}  "})
    item = PersonalTodo.objects.get()
    assert item.text == SECRET and item.owner == a
    assert SECRET in client.get("/me/todo/").content.decode()
    client.post(f"/me/todo/{item.pk}/toggle/")
    item.refresh_from_db()
    assert item.done_at is not None
    client.post(f"/me/todo/{item.pk}/remove/")
    item.refresh_from_db()
    assert item.deleted_at is not None  # soft delete only
    assert SECRET not in client.get("/me/todo/").content.decode()
    assert "متن کار" in client.post("/me/todo/", {"text": "   "}, follow=True).content.decode()
    logged = " ".join(
        str(e.after) + str(e.before) for e in ActivityEvent.objects.filter(action__startswith="todo.")
    )
    assert ActivityEvent.objects.filter(action__startswith="todo.").count() == 3
    assert "دارو" not in logged


def test_someone_else_cannot_see_or_change_it(two, login_as) -> None:
    a, b = two
    item = todos.add(a, SECRET)
    other = login_as(b)
    assert SECRET not in other.get("/me/todo/").content.decode()
    other.post(f"/me/todo/{item.pk}/toggle/")
    other.post(f"/me/todo/{item.pk}/remove/")
    item.refresh_from_db()
    assert item.done_at is None and item.deleted_at is None


def test_raw_sql_as_the_app_role_shows_only_own_rows(two) -> None:
    a, b = two
    todos.add(a, SECRET)
    with as_app(b.pk) as cur:
        cur.execute("SELECT count(*) FROM personal_todos")
        assert cur.fetchone()[0] == 0
    with as_app(None, system=True) as cur:  # not even the trusted system context
        cur.execute("SELECT count(*) FROM personal_todos")
        assert cur.fetchone()[0] == 0
    with as_app(a.pk) as cur:
        cur.execute("SELECT text FROM personal_todos")
        assert cur.fetchall() == [(SECRET,)]
    with pytest.raises(Exception), as_app(b.pk) as cur:  # noqa: B017 - RLS rejects the write
        cur.execute(
            "INSERT INTO personal_todos (owner_id, text, client_uuid, status, created_at, updated_at) "
            "VALUES (%s, 'x', gen_random_uuid(), 'active', now(), now())",
            [a.pk],
        )
    with pytest.raises(Exception), as_app(a.pk) as cur:  # noqa: B017 - no DELETE privilege
        cur.execute("DELETE FROM personal_todos")


def test_services_work_under_the_app_role(two) -> None:
    """Production connects as the non-owner role: the whole add/toggle/remove path must pass RLS."""
    a, _b = two
    with as_app(a.pk):
        item = todos.add(a, SECRET)
        todos.toggle(a, item.pk)
        assert todos.mine(a)[1][0].pk == item.pk
        todos.remove(a, item.pk)
        assert todos.mine(a) == ([], [])


def test_offline_add_is_idempotent(two) -> None:
    a, b = two
    op = uuid.uuid4()
    first, dup1 = offline.apply(a, op, "todo_add", {"text": SECRET})
    again, dup2 = offline.apply(a, op, "todo_add", {"text": SECRET})
    assert first.status == again.status == "applied" and dup2 and not dup1
    assert PersonalTodo.objects.count() == 1
    same_uuid = PersonalTodo.objects.get().client_uuid
    with transaction.atomic(), pytest.raises(todos.TodoError):
        todos.add(b, "x", same_uuid)  # someone else's uuid is not found, not reused
