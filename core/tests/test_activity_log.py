"""Append-only activity log: hash chain and trigger-based immutability."""

import itertools

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from core.activity import log_event, verify_chain
from core.models import ActivityEvent

pytestmark = pytest.mark.django_db


def _events(n=3):
    with transaction.atomic():
        for i in range(n):
            log_event(
                "test.event",
                object_type="thing",
                object_id=i,
                before={"v": i},
                after={"v": i + 1, "متن": "سلام"},
            )


def test_chain_links_and_verifies():
    _events()
    events = list(ActivityEvent.objects.order_by("id"))
    assert events[0].prev_hash == ""
    assert all(b.prev_hash == a.hash for a, b in itertools.pairwise(events))
    assert verify_chain().ok and verify_chain().checked == 3


def test_log_event_requires_transaction(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("core.activity.connection", SimpleNamespace(in_atomic_block=False))
    with pytest.raises(RuntimeError):
        log_event("outside")


def test_rolled_back_change_leaves_no_event():
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        log_event("will.rollback")
        _ = 1 / 0
    assert not ActivityEvent.objects.filter(action="will.rollback").exists()


@pytest.mark.parametrize("sql", ["UPDATE activity_events SET action = 'x'", "DELETE FROM activity_events"])
def test_update_and_delete_are_blocked_even_for_owner(sql):
    _events(1)
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute(sql)
    assert ActivityEvent.objects.count() == 1


def test_tampering_is_detected():
    _events(3)
    middle = ActivityEvent.objects.order_by("id")[1]
    # Simulate an attacker with owner rights who disables the trigger and edits a row.
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("ALTER TABLE activity_events DISABLE TRIGGER activity_events_append_only")
        cur.execute("UPDATE activity_events SET after = '{\"v\": 999}' WHERE id = %s", [middle.pk])
        cur.execute("ALTER TABLE activity_events ENABLE TRIGGER activity_events_append_only")
    report = verify_chain()
    assert not report.ok and report.broken_at == middle.pk


def test_deleted_event_is_detected():
    _events(3)
    middle = ActivityEvent.objects.order_by("id")[1]
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("ALTER TABLE activity_events DISABLE TRIGGER activity_events_append_only")
        cur.execute("DELETE FROM activity_events WHERE id = %s", [middle.pk])
        cur.execute("ALTER TABLE activity_events ENABLE TRIGGER activity_events_append_only")
    assert not verify_chain().ok
