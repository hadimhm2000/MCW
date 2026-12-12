"""Step 2.4: task cards with «مشاهده کردم» / «نمی‌توانم» / «انجام و تکمیل شد»."""

from __future__ import annotations

import pytest

from core.models import ActivityEvent, Notification
from work import flow
from work.models import Request, Task, TaskTransfer

pytestmark = pytest.mark.django_db


def _task(world, to="repairer"):
    req = flow.submit(
        world["worker"], flow.NewRequest(rtype=world["repair"], priority="normal", place="خط ۲")
    )
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world[to], "repairer")])
    return task


def test_seen_records_time_and_starts_work(world):
    task = _task(world)
    flow.mark_seen(world["repairer"], task)
    task.refresh_from_db()
    assert task.status == "in_progress"
    assert task.seen_at is not None and task.started_at is not None
    assert Notification.objects.filter(person=task.assigned_by, kind="task.seen").exists()
    assert Request.objects.get(pk=task.request_id).status == "in_progress"


def test_double_press_is_idempotent(world):
    task = _task(world)
    flow.mark_seen(world["repairer"], task)
    first = Task.objects.get(pk=task.pk).seen_at
    events = ActivityEvent.objects.count()
    flow.mark_seen(world["repairer"], task)
    assert Task.objects.get(pk=task.pk).seen_at == first
    assert ActivityEvent.objects.count() == events

    flow.mark_done(world["repairer"], task, note="تمام شد")
    done_at = Task.objects.get(pk=task.pk).done_at
    events = ActivityEvent.objects.count()
    flow.mark_done(world["repairer"], task, note="دوباره")
    t = Task.objects.get(pk=task.pk)
    assert t.done_at == done_at and t.done_note == "تمام شد"
    assert ActivityEvent.objects.count() == events


def test_double_decline_does_not_return_twice(world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="busy")
    transfers = TaskTransfer.objects.count()
    events = ActivityEvent.objects.count()
    flow.decline(world["repairer"], task, reason="busy")  # second press: no-op
    assert TaskTransfer.objects.count() == transfers
    assert ActivityEvent.objects.count() == events


def test_only_the_receiver_can_act(world):
    task = _task(world)
    for fn in (flow.mark_seen, flow.mark_done):
        with pytest.raises(flow.FlowError):
            fn(world["repairer2"], task)


def test_decline_needs_a_reason_and_note_for_other(world):
    task = _task(world)
    with pytest.raises(flow.FlowError):
        flow.decline(world["repairer"], task, reason="")
    with pytest.raises(flow.FlowError):
        flow.decline(world["repairer"], task, reason="other", note="  ")
    assert Task.objects.get(pk=task.pk).status == "assigned"


def test_reassign_to_a_suggested_colleague(world):
    task = _task(world)
    names = {s.person.pk for s in flow.reassign_suggestions(task)}
    assert world["repairer2"].pk in names and world["repairer"].pk not in names
    flow.decline(world["repairer"], task, reason="busy", to_person=world["repairer2"])
    task.refresh_from_db()
    assert task.assigned_to_id == world["repairer2"].pk
    assert task.status == "assigned" and task.reassign_count == 1
    assert Notification.objects.filter(person=world["repairer2"], kind="task.assigned").exists()


def test_cannot_reassign_to_self(world):
    task = _task(world)
    with pytest.raises(flow.FlowError):
        flow.decline(world["repairer"], task, reason="busy", to_person=world["repairer"])
    assert Task.objects.get(pk=task.pk).status == "assigned"


def test_return_to_supervisor(world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="no_part")
    task.refresh_from_db()
    supervisor = flow._supervisor_for(task)
    assert task.status == "declined" and task.assigned_to_id == supervisor.pk
    assert Notification.objects.filter(person=supervisor, kind="task.returned").exists()
    assert task in flow.returned_tasks(supervisor)
    assert ActivityEvent.objects.filter(action="task.returned_to_supervisor").exists()


def test_reassign_cap_returns_to_supervisor(world, settings):
    task = _task(world)
    a, b = world["repairer"], world["repairer2"]
    current, other = a, b
    for _ in range(3):
        flow.decline(current, task, reason="busy", to_person=other)
        current, other = other, current
    task.refresh_from_db()
    assert task.reassign_count == 3 and task.status == "assigned"
    flow.decline(current, task, reason="busy", to_person=other)
    task.refresh_from_db()
    assert task.status == "declined"
    assert task.assigned_to_id == flow._supervisor_for(task).pk
    assert task.reassign_count == 3


def test_supervisor_re_refers_returned_task(world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="on_leave")
    task.refresh_from_db()
    supervisor = task.assigned_to
    flow.supervisor_reassign(supervisor, task, world["repairer2"])
    task.refresh_from_db()
    assert task.status == "assigned" and task.assigned_to_id == world["repairer2"].pk
    assert task.reassign_count == 0


def test_stranger_cannot_re_refer(world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="on_leave")
    with pytest.raises(flow.FlowError):
        flow.supervisor_reassign(world["worker_b"], task, world["repairer2"])


def test_timestamps_visible_to_requester_and_supervisor(login_as, world):
    task = _task(world)
    flow.mark_seen(world["repairer"], task)
    for who in ("worker", "sup"):
        c = login_as(world[who])
        r = c.get(f"/requests/{task.request_id}/")
        assert r.status_code == 200
        assert "مشاهده" in r.content.decode()
    c = login_as(world["worker_b"])
    assert c.get(f"/tasks/{task.pk}/").status_code == 404


def test_card_buttons_follow_status(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    html = c.get("/tasks/").content.decode()
    assert "مشاهده کردم" in html and "نمی‌توانم" in html
    r = c.post(f"/tasks/{task.pk}/seen/", {"next": "/tasks/"})
    assert r.status_code == 302 and r["Location"].startswith("/tasks/")
    html = c.get("/tasks/").content.decode()
    assert "انجام و تکمیل شد" in html


def test_done_with_note_via_ui(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    c.post(f"/tasks/{task.pk}/seen/")
    r = c.post(f"/tasks/{task.pk}/done/", {"note": "قطعه عوض شد"})
    assert r.status_code == 302
    task.refresh_from_db()
    assert task.status == "done" and task.done_note == "قطعه عوض شد"


def test_cant_page_lists_reasons_and_suggestions(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    html = c.get(f"/tasks/{task.pk}/cant/").content.decode()
    assert world["repairer2"].full_name in html
    r = c.post(f"/tasks/{task.pk}/cant/", {"reason": "busy", "to": str(world["repairer2"].pk)})
    assert r.status_code == 302
    assert Task.objects.get(pk=task.pk).assigned_to_id == world["repairer2"].pk


def test_cant_rejects_person_outside_suggestions(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    r = c.post(f"/tasks/{task.pk}/cant/", {"reason": "busy", "to": str(world["worker_b"].pk)})
    assert r.status_code == 302
    assert Task.objects.get(pk=task.pk).assigned_to_id == world["repairer"].pk


def test_unsafe_next_is_ignored(login_as, world):
    task = _task(world)
    c = login_as(world["repairer"])
    r = c.post(f"/tasks/{task.pk}/seen/", {"next": "https://evil.example/"})
    assert r["Location"].startswith("/#task-")
