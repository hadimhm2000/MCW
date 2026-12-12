"""Step 2.9: shift handover with a fake clock (day shift, night shift, absent person, unresponsive
supervisor, person with several posts, holidays, offline resend)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone

from core.models import Holiday, Notification
from org import services
from org.models import PermissionTemplate, Shift
from shift import escalation, handover, schedule
from shift.models import DelayRecord, Handover, HandoverReceipt
from work import flow, routing
from work.models import TaskTransfer

pytestmark = pytest.mark.django_db

M = timedelta(minutes=1)
DAY = date(2026, 12, 14)  # a Monday


def at(h, m=0, day=DAY):
    return timezone.make_aware(datetime.combine(day, time(h, m)), timezone.get_current_timezone())


@pytest.fixture
def shifts(world):
    a = Shift.objects.create(name="الف", start_time=time(6), end_time=time(14))
    b = Shift.objects.create(name="ب", start_time=time(14), end_time=time(22))
    c = Shift.objects.create(name="ج", start_time=time(22), end_time=time(6), crosses_midnight=True)
    post = world["worker_a"]
    post.is_shift_position = True
    post.save()
    for who, shift in (("worker", a), ("worker2", b)):
        world[who].shift = shift
        world[who].save()
    return {"a": a, "b": b, "c": c}


def kinds(person, kind):
    return Notification.objects.filter(person=person, kind=kind).count()


def test_unit_active_and_next_shift(world, shifts):
    active, nxt = schedule.unit_shifts(world["worker_a"].unit_id, at(10))
    assert active == [shifts["a"]]
    assert [s for s, _ in nxt] == [shifts["b"]] and nxt[0][1] == at(14)


def test_day_shift_full_cycle(world, shifts):
    req = flow.submit(world["worker_b"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    flow.approve(world["sup_b"], req)
    (task,) = flow.refer(world["sup_b"], req, [(world["worker"], "worker")])
    assert handover.ensure_open(at(10)) == 1
    (h,) = handover.my_open(world["worker"], at(10))
    assert h.due_at == at(14) and h.shift_date == DAY
    handover.refresh_auto_items(h)
    assert h.items.filter(task=task, source="auto").exists()  # nothing open is forgotten

    escalation.run(now=at(13, 29))
    assert kinds(world["worker"], "handover.reminder") == 0
    escalation.run(now=at(13, 31))
    assert kinds(world["worker"], "handover.reminder") == 1

    item = h.items.get(task=task)
    handover.save_item(world["worker"], h, item=item, section="unfinished", text="قطعه سفارش داده شد")
    handover.save_item(world["worker"], h, section="warnings", text="کف سالن لغزنده است")
    h = handover.submit(world["worker"], h, now=at(13, 50))
    assert h.status == "submitted"
    receipt = HandoverReceipt.objects.get(handover=h)
    assert receipt.to_person_id == world["worker2"].pk and receipt.due_at == at(14, 15)
    assert kinds(world["worker2"], "handover.submitted") == 1
    assert kinds(world["sup"], "handover.submitted") == 1

    escalation.run(now=at(14, 1))
    assert kinds(world["sup"], "handover.missing") == 0  # it was submitted in time

    handover.read(world["worker2"], receipt, now=at(14, 5))
    task.refresh_from_db()
    assert task.assigned_to_id == world["worker2"].pk  # moved to the new shift with its history
    assert TaskTransfer.objects.filter(task=task, note="تحویل شیفت").exists()
    assert kinds(world["worker"], "handover.read") == 1
    escalation.run(now=at(15))
    assert not DelayRecord.objects.filter(kind__in=("handover_late", "read_late")).exists()


def test_night_shift_crossing_midnight(world, shifts):
    world["worker"].shift = shifts["c"]
    world["worker"].save()
    handover.ensure_open(at(23))
    h = Handover.objects.get(from_person=world["worker"])
    assert h.shift_date == DAY and h.due_at == at(6, day=DAY + timedelta(days=1))
    handover.ensure_open(at(2, day=DAY + timedelta(days=1)))
    assert Handover.objects.filter(from_person=world["worker"]).count() == 1  # same occurrence
    escalation.run(now=at(5, 31, day=DAY + timedelta(days=1)))
    assert kinds(world["worker"], "handover.reminder") == 1
    handover.submit(world["worker"], h, now=at(5, 50, day=DAY + timedelta(days=1)))
    # the next shift after the night shift is the morning one: nobody of this post works it here,
    # so the receipt goes to the unit's next shift (B starts the next afternoon)
    receipt = HandoverReceipt.objects.get(handover=h)
    assert receipt.to_person_id == world["worker2"].pk


def test_absent_person_ladder_and_excuse(world, shifts):
    handover.ensure_open(at(7))
    h = Handover.objects.get(from_person=world["worker"])
    escalation.run(now=at(14))
    assert kinds(world["sup"], "handover.missing") == 1
    assert (
        kinds(world["worker"], "handover.reminder") == 2
    )  # 30 minutes before was missed; reminded twice at the end
    handover.ensure_open(at(14, 1))
    h.refresh_from_db()
    assert h.status == "late"
    escalation.run(now=at(14, 16))
    record = DelayRecord.objects.get(person=world["worker"], kind="handover_late")
    assert kinds(world["worker"], "delay.recorded") == 1  # never without the person knowing
    assert kinds(world["sup"], "handover.missing") == 2
    escalation.run(now=at(14, 46))
    assert kinds(world["sup"], "handover.missing") == 3  # repeated
    escalation.excuse(world["sup"], record, "بیماری")
    record.refresh_from_db()
    assert record.status == "excused"
    late = handover.submit(world["worker"], h, now=at(16))
    assert late.status == "submitted"
    escalation.run(now=at(16, 1))
    record.refresh_from_db()
    assert record.actual_at == at(16, 1)


def test_unresponsive_supervisor_reaches_unit_head(world, shifts):
    handover.ensure_open(at(10))
    h = Handover.objects.get(from_person=world["worker"])
    handover.submit(world["worker"], h, now=at(13, 55))
    receipt = HandoverReceipt.objects.get(handover=h)
    escalation.run(now=at(14, 15))
    assert kinds(world["worker2"], "handover.read_required") == 1
    assert kinds(world["sup"], "handover.unread") == 1
    escalation.run(now=at(14, 30))
    assert DelayRecord.objects.filter(person=world["worker2"], kind="read_late").exists()
    assert kinds(world["mgr"], "handover.unread") == 1  # next upstream
    escalation.run(now=at(14, 45))
    head = routing.unit_head(world["worker2"])
    assert head is not None and kinds(head, "handover.unread") >= 1
    handover.read(world["worker2"], receipt, now=at(14, 50))
    escalation.run(now=at(15, 30))
    assert kinds(world["mgr"], "handover.unread") == 1  # nothing more once read


def test_person_with_several_posts(world, shifts):
    second = services.create_position(
        actor=None,
        unit=world["worker_a"].unit,
        title="اپراتور دوم",
        level="staff",
        template_id=PermissionTemplate.objects.get(code="executive").pk,
        parent=world["head_a"],
        is_shift_position=True,
    )
    second.assignments.create(person=world["worker"], is_primary=False)
    handover.ensure_open(at(10))
    rows = handover.my_open(world["worker"], at(10))
    assert {h.position_id for h in rows} == {world["worker_a"].pk, second.pk}
    handover.submit(world["worker"], rows[0], now=at(13))
    assert Handover.objects.filter(from_person=world["worker"], status="open").count() == 1
    escalation.run(now=at(14))
    assert kinds(world["sup"], "handover.missing") == 1  # only the one not submitted


def test_holiday_off_shift(world, shifts):
    shifts["a"].works_on_holidays = False
    shifts["a"].save()
    Holiday.objects.create(date=DAY, title="تعطیل رسمی")
    assert handover.ensure_open(at(10)) == 0
    shifts["b"].works_on_holidays = True
    assert schedule.occurrence_at(shifts["b"], at(15)) is not None


def test_offline_resend_and_double_press(world, shifts):
    handover.ensure_open(at(10))
    h = Handover.objects.get(from_person=world["worker"])
    key = uuid.uuid4()
    first = handover.submit(world["worker"], h, client_uuid=key, now=at(13))
    again = handover.submit(world["worker"], h, client_uuid=key, now=at(13, 1))
    assert first.pk == again.pk and again.submitted_at == at(13)
    handover.submit(world["worker"], h, now=at(13, 2))
    assert HandoverReceipt.objects.filter(handover=h).count() == 1


def test_illegal_transitions(world, shifts):
    for current, new in (("submitted", "open"), ("confirmed", "submitted"), ("open", "confirmed")):
        with pytest.raises(handover.HandoverError):
            handover.check_transition(current, new)
    handover.ensure_open(at(10))
    h = Handover.objects.get(from_person=world["worker"])
    handover.submit(world["worker"], h, now=at(13))
    with pytest.raises(handover.HandoverError):
        handover.save_item(world["worker"], h, text="دیر")


def test_supervisor_confirms_whole_shift(world, shifts):
    handover.ensure_open(at(10))
    h = Handover.objects.get(from_person=world["worker"])
    with pytest.raises(handover.HandoverError):
        handover.confirm_group(world["sup"], h.unit_id, h.shift_id, h.shift_date)  # nothing submitted
    handover.submit(world["worker"], h, now=at(13))
    with pytest.raises(handover.HandoverError):
        handover.confirm_group(world["sup_b"], h.unit_id, h.shift_id, h.shift_date)  # not his people
    assert handover.confirm_group(world["sup"], h.unit_id, h.shift_id, h.shift_date) == 1
    h.refresh_from_db()
    assert h.status == "confirmed" and h.supervisor_confirmed_by_id == world["sup"].pk


def test_shift_supervisor_override(world, shifts):
    row = routing.primary_row(world["worker"])
    row.shift_supervisor = world["sup_b"]
    row.save()
    handover.ensure_open(at(10))
    escalation.run(now=at(14))
    assert kinds(world["sup_b"], "handover.missing") == 1 and kinds(world["sup"], "handover.missing") == 0


def test_pages(login_as, world, shifts, monkeypatch):
    now = timezone.now()
    shifts["a"].start_time = (
        (timezone.localtime(now) - timedelta(hours=1)).time().replace(second=0, microsecond=0)
    )
    shifts["a"].end_time = (
        (timezone.localtime(now) + timedelta(hours=1)).time().replace(second=0, microsecond=0)
    )
    shifts["a"].crosses_midnight = shifts["a"].end_time < shifts["a"].start_time
    shifts["a"].save()
    shifts["b"].start_time = shifts["a"].end_time
    shifts["b"].end_time = (
        (timezone.localtime(now) + timedelta(hours=5)).time().replace(second=0, microsecond=0)
    )
    shifts["b"].crosses_midnight = shifts["b"].end_time < shifts["b"].start_time
    shifts["b"].save()
    c = login_as(world["worker"])
    html = c.get("/handover/").content.decode()
    assert "پایان شیفت" in html and "کارهای نیمه‌تمام" in html
    h = Handover.objects.get(from_person=world["worker"])
    c.post(f"/handover/{h.pk}/item/", {"section": "notes", "text": "همه چیز مرتب است"})
    assert h.items.filter(text="همه چیز مرتب است").exists()
    c.post(f"/handover/{h.pk}/submit/", {"client_uuid": str(uuid.uuid4())})
    h.refresh_from_db()
    assert h.status == "submitted"
    r = login_as(world["worker2"])
    assert "تحویل شیفت تازه دارید" in r.get("/").content.decode()  # banner until read
    assert "همه چیز مرتب است" in r.get("/handover/received/").content.decode()
    receipt = HandoverReceipt.objects.get(handover=h)
    r.post(f"/handover/receipt/{receipt.pk}/read/")
    assert "تحویل شیفت تازه دارید" not in r.get("/").content.decode()
    s = login_as(world["sup"])
    assert world["worker"].full_name in s.get("/handover/review/").content.decode()
    s.post(
        "/handover/review/confirm/",
        {"unit": h.unit_id, "shift": h.shift_id, "date": h.shift_date.isoformat()},
    )
    h.refresh_from_db()
    assert h.status == "confirmed"
    assert login_as(world["worker_b"]).get(f"/handover/{h.pk}/").status_code == 404
    assert "سابقه تأخیرهای من" in c.get("/delays/").content.decode()


def test_shift_admin(login_as, admin_person):
    c = login_as(admin_person)
    c.post("/admin/shifts/", {"name": "شب", "start_time": "22:00", "end_time": "06:00", "active": "1"})
    s = Shift.objects.get(name="شب")
    assert s.crosses_midnight and not s.works_on_holidays
    c.post(
        "/admin/shifts/",
        {"id": s.pk, "name": "شب", "start_time": "23:00", "end_time": "07:00", "works_on_holidays": "1"},
    )
    s.refresh_from_db()
    assert s.start_time == time(23) and s.works_on_holidays
