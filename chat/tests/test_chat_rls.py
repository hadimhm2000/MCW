"""Raw SQL proof that only members read chat rows (AGENTS.md rule 4), the admin included."""

from __future__ import annotations

import uuid

import pytest
from django.db.utils import ProgrammingError

from chat import services
from core.tests.test_rls import as_app

pytestmark = pytest.mark.django_db

TABLES = ("messages", "channel_members", "channels", "message_versions", "mentions")


def _count(person_id, table):
    with as_app(person_id) as cur:
        cur.execute(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table names
        return cur.fetchone()[0]


def test_outsider_and_admin_read_nothing(chat, admin_person):
    msg, _ = services.send(chat["worker"], chat["room"], "محرمانه", uuid.uuid4(), mentions=[chat["sup"].pk])
    services.edit(chat["worker"], msg.pk, "محرمانه ۲")
    for outsider in (chat["worker_b"], admin_person, chat["ceo_person"]):
        for table in TABLES:
            assert _count(outsider.pk, table) == 0, (table, outsider)
    assert _count(chat["worker2"].pk, "messages") == 1
    assert _count(None, "messages") == 0


def test_outsider_cannot_insert_into_channel(chat):
    with pytest.raises(ProgrammingError), as_app(chat["worker_b"].pk) as cur:
        cur.execute(
            "INSERT INTO messages (channel_id, sender_id, body, search_text, kind, urgent, created_at, client_uuid)"
            " VALUES (%s, %s, 'x', 'x', 'text', false, now(), %s)",
            [chat["channel"].pk, chat["worker_b"].pk, str(uuid.uuid4())],
        )


def test_dm_is_private_to_its_two_people(chat):
    dm = services.open_dm(chat["worker"], chat["repairer"])
    services.send(chat["worker"], f"v{dm.pk}", "خصوصی", uuid.uuid4())
    assert _count(chat["repairer"].pk, "messages") == 1
    assert _count(chat["sup"].pk, "messages") == 0
    assert _count(chat["sup"].pk, "conversations") == 0


def test_direct_chat_names_a_partner_outside_the_persons_scope(chat):
    """A worker (scope "self") still sees who a direct chat is with, and pinned messages keep their sender."""
    worker, repairer = chat["worker"], chat["repairer"]
    conv = services.open_dm(repairer, worker)
    msg, _ = services.send(repairer, f"v{conv.pk}", "سلام", uuid.uuid4())
    with as_app(worker.pk) as cur:
        cur.execute("SELECT count(*) FROM persons WHERE id = %s", [repairer.pk])
        assert cur.fetchone()[0] == 0
        direct = services.sidebar(worker)["direct"]
        assert [d["name"] for d in direct] == [repairer.full_name]
        services.pin(worker, msg.pk)
        room = services.get_room(worker, f"v{conv.pk}")
        assert [m.sender.pk for m in services.pinned(room)] == [repairer.pk]
