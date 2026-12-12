"""Step 2.10: offline queue — idempotent sync endpoint, out-of-order delivery, conflict rules."""

from __future__ import annotations

import json
import uuid
from datetime import time

import pytest
from django.utils import timezone

from core.models import ActivityEvent, ClientOperation
from work import flow
from work.models import Request, Task

pytestmark = pytest.mark.django_db


def send(client, kind, payload, key=None):
    body = {
        "client_uuid": str(key or uuid.uuid4()),
        "kind": kind,
        "payload": payload,
        "client_at": "2026-12-12T10:00:00Z",
    }
    return client.post("/api/offline/", json.dumps(body), content_type="application/json")


def _task(world, to="repairer"):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world[to], "repairer")])
    return task


def test_duplicate_delivery_creates_one_request(login_as, world):
    c = login_as(world["worker"])
    key = uuid.uuid4()
    payload = {"type": "repair", "place": "خط ۲", "description": "نشتی روغن", "priority": "important"}
    first = send(c, "request_submit", payload, key).json()
    events = ActivityEvent.objects.count()
    second = send(c, "request_submit", payload, key).json()
    assert first["status"] == "applied" and second["status"] == "applied"
    assert second["duplicate"] is True and second["url"] == first["url"]
    assert Request.objects.filter(client_uuid=key).count() == 1
    assert ActivityEvent.objects.count() == events  # the resend changed nothing


def test_same_uuid_via_form_and_queue_is_one_request(login_as, world):
    """The page form posted (slow network) and the queue resent it later with the same client_uuid."""
    c = login_as(world["worker"])
    key = uuid.uuid4()
    c.post("/requests/new/repair/", {"place": "خط ۱", "priority": "normal", "client_uuid": str(key)})
    send(c, "request_submit", {"type": "repair", "place": "خط ۱"}, key)
    assert Request.objects.filter(client_uuid=key).count() == 1


def test_out_of_order_done_before_seen(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    done = send(c, "task_done", {"task_id": task.pk, "note": "تعویض شد"}).json()
    seen = send(c, "task_seen", {"task_id": task.pk}).json()
    assert done["status"] == "applied" and seen["status"] == "applied"
    task.refresh_from_db()
    assert task.status == "done" and task.done_note == "تعویض شد"


def test_conflict_task_reassigned_while_offline(login_as, world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="busy", to_person=world["repairer2"])  # from another device
    c = login_as(world["repairer"])
    result = send(c, "task_done", {"task_id": task.pk}).json()
    assert result["status"] == "conflict" and "نفر دیگری" in result["message"]
    task.refresh_from_db()
    assert task.status == "assigned" and task.assigned_to_id == world["repairer2"].pk


def test_conflict_task_returned_to_supervisor(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    send(c, "task_cant", {"task_id": task.pk, "reason": "no_part"})
    result = send(c, "task_seen", {"task_id": task.pk}).json()
    assert result["status"] == "conflict"


def test_cant_offline_with_suggested_person(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    result = send(
        c, "task_cant", {"task_id": task.pk, "reason": "busy", "to": str(world["repairer2"].pk)}
    ).json()
    assert result["status"] == "applied"
    assert Task.objects.get(pk=task.pk).assigned_to_id == world["repairer2"].pk
    bad = send(c, "task_cant", {"task_id": task.pk, "reason": "busy", "to": str(world["worker_b"].pk)}).json()
    assert bad["status"] in ("conflict", "rejected")


def test_rejections(login_as, world, make_person):
    task = _task(world)
    c = login_as(world["worker_b"])
    assert send(c, "task_seen", {"task_id": task.pk}).json()["status"] == "rejected"  # cannot see it
    assert send(c, "made_up", {}).json()["status"] == "rejected"
    assert c.post("/api/offline/", "{bad", content_type="application/json").status_code == 400
    key = uuid.uuid4()
    login_as(world["worker"])
    send(c, "request_submit", {"type": "repair"}, key)
    other = login_as(world["worker2"])
    assert (
        send(other, "request_submit", {"type": "repair"}, key).json()["status"] == "rejected"
    )  # not his uuid


def test_handover_offline_resend(login_as, world):
    from org.models import Shift
    from shift import handover
    from shift.models import Handover

    post = world["worker_a"]
    post.is_shift_position = True
    post.save()
    now = timezone.localtime()
    start = (now.replace(minute=0, second=0, microsecond=0)).time()
    end = time((now.hour + 2) % 24)
    world["worker"].shift = Shift.objects.create(
        name="آزمایشی", start_time=start, end_time=end, crosses_midnight=end < start
    )
    world["worker"].save()
    handover.ensure_open(timezone.now())
    h = Handover.objects.get(from_person=world["worker"])
    c = login_as(world["worker"])
    key = uuid.uuid4()
    assert (
        send(c, "handover_submit", {"handover_id": h.pk, "note": "مرتب"}, key).json()["status"] == "applied"
    )
    assert send(c, "handover_submit", {"handover_id": h.pk, "note": "مرتب"}, key).json()["duplicate"] is True
    h.refresh_from_db()
    assert h.status == "submitted" and h.client_uuid == key
    assert ClientOperation.objects.filter(client_uuid=key).count() == 1


def test_pages_load_the_queue_scripts(login_as, world):
    html = login_as(world["repairer"]).get("/").content.decode()
    assert "js/kh-queue.js" in html and "js/offline.js" in html and 'id="kh-offline-bar"' in html
    sw = login_as(world["repairer"]).get("/sw.js").content.decode()
    assert 'importScripts("/static/js/kh-queue.js")' in sw and '"kh-offline"' in sw


def test_forms_are_marked_for_offline(login_as, world):
    task = _task(world)
    html = login_as(world["repairer"]).get("/tasks/").content.decode()
    assert f'data-offline="task_seen" data-task-id="{task.pk}"' in html
    html = login_as(world["worker"]).get("/requests/new/repair/?place=x").content.decode()
    assert 'data-offline="request_submit"' in html and 'name="client_uuid"' in html
