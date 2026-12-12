"""Step 2.3: request state machine, supervisor approval and referral, requester actions."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from core.models import ActivityEvent, Notification
from org.access import clear_cache
from org.models import Delegation
from work import flow
from work.models import Request, Task

pytestmark = pytest.mark.django_db


def _submit(world, person=None, rtype=None, priority="normal"):
    return flow.submit(
        person or world["worker"], flow.NewRequest(rtype=rtype or world["repair"], priority=priority)
    )


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("submitted", "assigned"),
        ("submitted", "done"),
        ("rejected", "approved"),
        ("approved", "closed"),
        ("assigned", "closed"),
        ("closed", "submitted"),
        ("cancelled", "submitted"),
    ],
)
def test_illegal_request_transitions_are_rejected(current, new):
    with pytest.raises(flow.FlowError):
        flow.check_request_transition(current, new)


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("assigned", "done"),
        ("assigned", "closed"),
        ("declined", "done"),
        ("closed", "assigned"),
        ("done", "seen"),
    ],
)
def test_illegal_task_transitions_are_rejected(current, new):
    with pytest.raises(flow.FlowError):
        flow.check_task_transition(current, new)


def test_every_legal_target_is_a_known_status():
    from work.models import RequestStatus, TaskStatus

    for table, values in (
        (flow.REQUEST_TRANSITIONS, RequestStatus.values),
        (flow.TASK_TRANSITIONS, TaskStatus.values),
    ):
        assert set(table) == set(values)
        for targets in table.values():
            assert set(targets) <= set(values)


def test_referral_without_approval_is_impossible(world):
    req = _submit(world)
    with pytest.raises(flow.FlowError, match="بدون تأیید"):
        flow.refer(world["sup"], req, [(world["repairer"], "repairer")])
    assert not Task.objects.exists()


def test_full_path_approve_refer_seen_done_confirm(world):
    req = _submit(world)
    events_before = ActivityEvent.objects.count()
    flow.approve(world["sup"], req)
    tasks = flow.refer(world["sup"], req, [(world["repairer"], "repairer"), (world["mhead"], "responsible")])
    assert {t.assigned_to for t in tasks} == {world["repairer"], world["mhead"]}
    req.refresh_from_db()
    assert req.status == "assigned" and req.approver == world["sup"]
    for task in tasks:
        flow.mark_seen(task.assigned_to, task)
    req.refresh_from_db()
    assert req.status == "in_progress"
    flow.mark_done(world["repairer"], tasks[0], note="عوض شد")
    req.refresh_from_db()
    assert req.status == "in_progress"  # one receiver is still working
    flow.mark_done(world["mhead"], tasks[1])
    req.refresh_from_db()
    assert req.status == "done"
    flow.confirm(world["worker"], req)
    req.refresh_from_db()
    assert req.status == "closed" and req.closed_at is not None
    assert set(Task.objects.values_list("status", flat=True)) == {"closed"}
    kinds = set(Notification.objects.filter(person=world["worker"]).values_list("kind", flat=True))
    assert {"request.approved", "request.assigned", "request.seen", "request.done"} <= kinds
    assert ActivityEvent.objects.count() - events_before >= 10


def test_reject_needs_reason_then_requester_fixes_and_resends(world):
    req = _submit(world)
    with pytest.raises(flow.FlowError, match="دلیل"):
        flow.reject(world["sup"], req, "  ")
    flow.reject(world["sup"], req, "محل دقیق را بنویسید")
    req.refresh_from_db()
    assert req.status == "rejected" and req.reject_reason
    assert Notification.objects.filter(person=world["worker"], kind="request.rejected").exists()
    with pytest.raises(flow.FlowError):
        flow.resubmit(world["worker2"], req, description="", place="")
    flow.resubmit(world["worker"], req, description="پرس ۲، یاتاقان", place="پرس ۲")
    req.refresh_from_db()
    assert req.status == "submitted" and req.place_text == "پرس ۲"


def test_only_the_supervisor_or_delegate_decides(world):
    req = _submit(world)
    for outsider in (world["worker2"], world["sup_b"], world["worker"]):
        with pytest.raises(flow.FlowError):
            flow.approve(outsider, req)
    now = timezone.now()
    Delegation.objects.create(
        position=world["head_a"],
        delegate_person=world["sup_b"],
        from_at=now - timedelta(hours=1),
        to_at=now + timedelta(days=1),
        set_by=world["mgr"],
    )
    clear_cache(world["sup_b"])
    assert req in flow.pending_approvals(world["sup_b"])
    flow.approve(world["sup_b"], req)
    req.refresh_from_db()
    assert req.status == "approved" and req.approver == world["sup_b"]


def test_requester_who_is_a_supervisor_goes_to_own_upstream(world):
    req = _submit(world, person=world["sup"])
    assert req.approval_position == world["manager"]
    with pytest.raises(flow.FlowError):
        flow.approve(world["sup"], req)
    flow.approve(world["mgr"], req)
    req.refresh_from_db()
    assert req.approver == world["mgr"]


def test_reports_to_override_decides(world):
    row = world["worker"].assignments.get()
    row.reports_to = world["sup_b"]
    row.save()
    req = _submit(world)
    assert req.approval_person == world["sup_b"] and req.approval_position is None
    with pytest.raises(flow.FlowError):
        flow.approve(world["sup"], req)
    flow.approve(world["sup_b"], req)


def test_requester_sends_back_and_work_returns_to_same_people(world):
    req = _submit(world)
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world["repairer"], "repairer")])
    flow.mark_done(world["repairer"], task)
    flow.reopen(world["worker"], req, "هنوز صدا می‌دهد")
    task.refresh_from_db()
    req.refresh_from_db()
    assert task.status == "assigned" and task.done_at is None and req.status == "assigned"
    assert Notification.objects.filter(person=world["repairer"], kind="request.reopened").exists()
    with pytest.raises(flow.FlowError):
        flow.confirm(world["worker"], req)  # not done yet


def test_cancel_only_by_requester_before_decision(world):
    req = _submit(world)
    with pytest.raises(flow.FlowError):
        flow.cancel(world["sup"], req)
    flow.cancel(world["worker"], req)
    req.refresh_from_db()
    assert req.status == "cancelled"
    with pytest.raises(flow.FlowError):
        flow.approve(world["sup"], req)


def test_suggestions_come_from_responding_unit_with_labels(world):
    req = _submit(world)
    labels = {s.person: s.role_label for s in flow.suggestions(req)}
    assert labels == {
        world["mhead"]: "responsible",
        world["repairer"]: "worker",
        world["repairer2"]: "worker",
    }


def test_ui_approve_and_refer_to_all(login_as, world):
    req = _submit(world)
    c = login_as(world["sup"])
    page = c.get(f"/requests/{req.pk}/").content.decode()
    assert "تأیید و ارجاع" in page and world["repairer"].full_name in page
    c.post(
        f"/requests/{req.pk}/act/",
        {"action": "approve_refer", "all": "1", f"role_{world['repairer'].pk}": "repairer"},
    )
    assert Task.objects.filter(request=req).count() == 3
    assert Task.objects.get(request=req, assigned_to=world["repairer"]).role_label == "repairer"


def test_ui_reject_and_visibility(login_as, world):
    req = _submit(world)
    login_as(world["worker_b"])
    from django.test import Client

    other = Client()
    from identity.models import LoginSession
    from identity.sessions import SESSION_COOKIE, hash_key, new_session_key

    key = new_session_key()
    LoginSession.objects.create(person=world["worker_b"], key_hash=hash_key(key))
    other.cookies[SESSION_COOKIE] = key
    assert other.get(f"/requests/{req.pk}/").status_code == 404  # not his request
    c = login_as(world["sup"])
    c.post(f"/requests/{req.pk}/act/", {"action": "reject", "reason": ""})
    assert Request.objects.get(pk=req.pk).status == "submitted"
    c.post(f"/requests/{req.pk}/act/", {"action": "reject", "reason": "تکراری است"})
    assert Request.objects.get(pk=req.pk).status == "rejected"


def test_approvals_page_and_one_tap_approve(login_as, world):
    urgent = _submit(world, priority="urgent")
    normal = _submit(world)
    c = login_as(world["sup"])
    html = c.get("/approvals/").content.decode()
    assert html.index(f"/requests/{urgent.pk}/") < html.index(f"/requests/{normal.pk}/")
    c.post(f"/requests/{normal.pk}/approve/")
    assert Request.objects.get(pk=normal.pk).status == "approved"
