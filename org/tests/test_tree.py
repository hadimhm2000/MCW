"""Closure table maintenance and loop protection."""

import pytest
from django.db import IntegrityError, transaction

from conftest import paths_of
from core.models import ActivityEvent
from org import services
from org.models import PositionChange, PositionPath
from org.services import OrgError

pytestmark = pytest.mark.django_db


def test_create_builds_paths(org_tree):
    t = org_tree
    assert paths_of(t["worker_a"]) == {
        (t["worker_a"].pk, 0),
        (t["head_a"].pk, 1),
        (t["manager"].pk, 2),
        (t["ceo"].pk, 3),
        (t["board"].pk, 4),
    }
    assert services.ancestor_ids(t["worker_a"]) == [
        t["board"].pk,
        t["ceo"].pk,
        t["manager"].pk,
        t["head_a"].pk,
    ]


def test_move_rebuilds_subtree_paths(org_tree):
    t = org_tree
    services.move_position(actor=None, position=t["head_a"], new_parent=t["ceo"])
    assert paths_of(t["worker_a"]) == {
        (t["worker_a"].pk, 0),
        (t["head_a"].pk, 1),
        (t["ceo"].pk, 2),
        (t["board"].pk, 3),
    }
    assert t["head_a"].pk not in services.descendant_ids(t["manager"])
    assert PositionPath.objects.count() == services.rebuild_paths()  # consistent with a full rebuild


def test_loop_is_rejected_by_service(org_tree):
    t = org_tree
    with pytest.raises(OrgError):
        services.move_position(actor=None, position=t["manager"], new_parent=t["worker_a"])
    with pytest.raises(OrgError):
        services.move_position(actor=None, position=t["manager"], new_parent=t["manager"])


def test_loop_is_rejected_by_database_trigger(org_tree):
    t = org_tree
    with pytest.raises(IntegrityError), transaction.atomic():
        type(t["manager"]).objects.filter(pk=t["manager"].pk).update(parent_position=t["worker_a"])


def test_only_board_may_have_no_parent(org_tree, template):
    with pytest.raises(OrgError):
        services.create_position(
            actor=None,
            unit=org_tree["unit"],
            title="یتیم",
            level="staff",
            template_id=template.pk,
            parent=None,
        )


def test_deactivate_instead_of_delete(org_tree, make_person):
    t = org_tree
    with pytest.raises(RuntimeError):
        t["worker_b"].delete()
    person = make_person()
    t["worker_b"].assignments.create(person=person)
    with pytest.raises(OrgError):
        services.deactivate_position(actor=None, position=t["worker_b"])
    with pytest.raises(OrgError):
        services.deactivate_position(actor=None, position=t["head_a"])  # has an active child
    services.deactivate_position(actor=None, position=t["worker_a"])
    t["worker_a"].refresh_from_db()
    assert t["worker_a"].status == "inactive" and t["worker_a"].deleted_at is not None


def test_changes_are_logged(org_tree):
    t = org_tree
    services.update_position(actor=None, position=t["worker_a"], title="اپراتور ارشد")
    event = ActivityEvent.objects.filter(action="position.updated").get()
    assert event.before is not None and event.after is not None
    assert event.before["title"] == "اپراتور الف" and event.after["title"] == "اپراتور ارشد"
    assert PositionChange.objects.filter(object=f"position:{t['worker_a'].pk}").count() == 2
