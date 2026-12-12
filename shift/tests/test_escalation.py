"""Step 2.5: the generic escalation engine, driven by a fake clock."""

from __future__ import annotations

from datetime import timedelta

import pytest

from core.config import set_setting
from core.models import Notification
from org.models import Shift
from shift import escalation
from shift.models import DelayRecord, EscalationLog, EscalationRule, Handover, HandoverReceipt
from work import flow
from work.models import Task

pytestmark = pytest.mark.django_db

M = timedelta(minutes=1)


def _task(world, priority="normal", to="repairer"):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority=priority))
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world[to], "repairer")])
    return task


def _kinds(person):
    return list(
        Notification.objects.filter(person=person, kind__startswith="followup").values_list("kind", flat=True)
    )


def test_defaults_come_from_settings(world):
    rule = EscalationRule.objects.get(kind="task_unseen", target="self")
    assert escalation.offset_of(rule) == 30 * M
    set_setting("escalation.task", {"remind_unseen_minutes": 10}, actor=None)
    assert escalation.offset_of(rule) == 10 * M
    before = EscalationRule.objects.get(kind="handover_submit", target="self", setting_key="shift.reminders")
    assert escalation.offset_of(before) == -30 * M


def test_reminder_then_supervisor_alert(world):
    task = _task(world)
    t0 = task.assigned_at
    escalation.run(now=t0 + 29 * M)
    assert _kinds(world["repairer"]) == []
    escalation.run(now=t0 + 31 * M)
    assert _kinds(world["repairer"]) == ["followup.reminder"]
    assert _kinds(world["sup"]) == []
    escalation.run(now=t0 + 121 * M)
    assert _kinds(world["sup"]) == ["followup.supervisor"]


def test_urgent_task_alerts_supervisor_after_30_minutes(world):
    task = _task(world, priority="urgent")
    escalation.run(now=task.assigned_at + 31 * M)
    assert "followup.supervisor" in _kinds(world["sup"])


def test_no_duplicate_alerts_on_repeated_runs(world):
    task = _task(world)
    later = task.assigned_at + 200 * M
    for _ in range(4):
        escalation.run(now=later)
    escalation.run(now=later + 5 * M)
    assert _kinds(world["repairer"]).count("followup.reminder") == 1
    assert _kinds(world["sup"]).count("followup.supervisor") == 1
    assert EscalationLog.objects.filter(ref_id=task.pk).count() == 2


def test_seen_task_stops_unseen_ladder(world):
    task = _task(world)
    flow.mark_seen(world["repairer"], task)
    escalation.run(now=task.assigned_at + 300 * M)
    assert _kinds(world["repairer"]) == [] and _kinds(world["sup"]) == []


def test_overdue_marks_delayed_records_delay_and_escalates(world):
    task = _task(world)
    flow.mark_seen(world["repairer"], task)
    due = Task.objects.get(pk=task.pk).due_at
    report = escalation.run(now=due + M)
    task.refresh_from_db()
    assert task.is_delayed and report.marked_delayed == 1
    record = DelayRecord.objects.get(ref_id=task.pk, kind="task_late")
    assert record.person_id == world["repairer"].pk and record.notified_person_at is not None
    assert Notification.objects.filter(person=world["repairer"], kind="delay.recorded").exists()
    above = escalation.targets_for(
        EscalationRule.objects.get(kind="task_overdue", target="next_superior"),
        escalation.Item("work.task", task.pk, task, due, world["repairer"], world["sup"]),
    )[0]
    assert above.pk == world["mgr"].pk
    assert "followup.escalated" not in _kinds(world["mgr"])
    escalation.run(now=due + 121 * M)
    assert _kinds(world["mgr"]) == ["followup.escalated"]
    # running again changes nothing
    escalation.run(now=due + 200 * M)
    assert DelayRecord.objects.filter(ref_id=task.pk).count() == 1
    assert _kinds(world["mgr"]) == ["followup.escalated"]


def test_finished_work_closes_the_delay(world):
    task = _task(world)
    due = task.due_at
    escalation.run(now=due + M)
    flow.mark_done(world["repairer"], task)
    report = escalation.run(now=due + 2 * M)
    assert report.resolved == 1
    assert DelayRecord.objects.get(ref_id=task.pk).actual_at is not None


def test_delay_of_returned_task_is_in_supervisor_name(world):
    task = _task(world)
    flow.decline(world["repairer"], task, reason="busy")
    task.refresh_from_db()
    escalation.run(now=task.due_at + M)
    record = DelayRecord.objects.get(ref_id=task.pk)
    assert record.person_id == task.assigned_to_id != world["repairer"].pk


def test_excused_delay(world):
    task = _task(world)
    escalation.run(now=task.due_at + M)
    record = DelayRecord.objects.get(ref_id=task.pk)
    with pytest.raises(escalation.EscalationError):
        escalation.excuse(world["repairer"], record, "بیماری")  # not for oneself
    with pytest.raises(escalation.EscalationError):
        escalation.excuse(world["mhead"], record, " ")  # reason required
    escalation.excuse(world["mhead"], record, "بیماری")
    record.refresh_from_db()
    assert record.status == "excused" and record.excused_by_id == world["mhead"].pk
    assert Notification.objects.filter(person=world["repairer"], kind="delay.excused").exists()
    escalation.run(now=task.due_at + 300 * M)
    record.refresh_from_db()
    assert record.status == "excused"
    assert DelayRecord.objects.filter(ref_id=task.pk).count() == 1


def test_stranger_cannot_excuse(world):
    task = _task(world)
    escalation.run(now=task.due_at + M)
    record = DelayRecord.objects.get(ref_id=task.pk)
    with pytest.raises(escalation.EscalationError):
        escalation.excuse(world["worker_b"], record, "x")


def test_approval_reminder_and_escalation(world):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    escalation.run(now=req.created_at + 31 * M)
    assert _kinds(world["sup"]) == ["followup.supervisor"]
    escalation.run(now=req.created_at + 121 * M)
    assert _kinds(world["mgr"]) == ["followup.escalated"]
    record = DelayRecord.objects.get(kind="approval_late", ref_id=req.pk)
    assert record.person_id == world["sup"].pk


def _handover(world, end):
    shift = Shift.objects.create(name="صبح")
    return Handover.objects.create(
        unit=world["head_a"].unit, shift=shift, shift_date=end.date(), from_person=world["worker"], due_at=end
    )


def test_handover_ladder_with_repeats_and_acknowledge(world):
    from django.utils import timezone

    end = timezone.now().replace(microsecond=0)
    h = _handover(world, end)
    escalation.run(now=end - 31 * M)
    assert Notification.objects.filter(person=world["worker"], kind="handover.reminder").count() == 0
    escalation.run(now=end - 29 * M)
    assert Notification.objects.filter(person=world["worker"], kind="handover.reminder").count() == 1
    escalation.run(now=end)
    assert Notification.objects.filter(person=world["worker"], kind="handover.reminder").count() == 2
    assert Notification.objects.filter(person=world["sup"], kind="handover.missing").count() == 1
    escalation.run(now=end + 16 * M)
    assert DelayRecord.objects.filter(kind="handover_late", person=world["worker"], ref_id=h.pk).exists()
    assert Notification.objects.filter(person=world["sup"], kind="handover.missing").count() == 2
    escalation.run(now=end + 46 * M)  # repeat every 30 minutes
    assert Notification.objects.filter(person=world["sup"], kind="handover.missing").count() == 3
    escalation.acknowledge(world["sup"], "shift.handover", h.pk)  # «پیگیری شد»
    escalation.run(now=end + 80 * M)
    assert Notification.objects.filter(person=world["sup"], kind="handover.missing").count() == 3


def test_unread_handover_goes_to_head(world):
    from django.utils import timezone

    start = timezone.now().replace(microsecond=0)
    h = _handover(world, start)
    h.status = "submitted"
    h.save()
    receipt = HandoverReceipt.objects.create(handover=h, to_person=world["worker2"], due_at=start)
    escalation.run(now=start)
    assert Notification.objects.filter(person=world["worker2"], kind="handover.read_required").exists()
    assert Notification.objects.filter(person=world["sup"], kind="handover.unread").exists()
    escalation.run(now=start + 16 * M)
    assert DelayRecord.objects.filter(kind="read_late", person=world["worker2"], ref_id=receipt.pk).exists()
    assert Notification.objects.filter(person=world["mgr"], kind="handover.unread").exists()


def test_inactive_rule_is_skipped(world):
    EscalationRule.objects.filter(kind="task_unseen").update(active=False)
    task = _task(world)
    escalation.run(now=task.assigned_at + 300 * M)
    assert _kinds(world["repairer"]) == []


def test_beat_task_runs(world):
    from shift.tasks import run_escalations

    assert set(run_escalations()) == {"alerts", "delays", "marked_delayed", "resolved"}
