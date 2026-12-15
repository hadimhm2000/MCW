"""Step 2.8: duties (branch limits, «دیدم», versions, report) and colleagues (cross-unit approval)."""

from __future__ import annotations

from typing import Any

import pytest

from core.models import Notification
from identity import invites
from identity.models import InvitePurpose, InviteRequest
from org.models import DutyAck, PositionDuty
from shift import escalation
from work import colleagues, duties

pytestmark = pytest.mark.django_db


def _post(world, key):
    from work.routing import primary_position

    # people keys hide some position keys in the fixture (worker_b is a person there)
    return world[key] if key in ("worker_a", "head_a", "manager") else primary_position(world[key])


def _duty(world, actor="sup", position="worker_a", **kw):
    data = duties.DutyData(
        title=kw.pop("title", "چک‌لیست روزانه واحد"), frequency=kw.pop("frequency", "daily"), **kw
    )
    return duties.save_duty(world[actor], _post(world, position), data)


# --- duties ---------------------------------------------------------------------------------------


def test_supervisor_defines_duty_in_branch_and_holders_are_told(world):
    duty = _duty(world)
    assert duty.version == 1
    for who in ("worker", "worker2"):
        assert Notification.objects.filter(person=world[who], kind="duty.changed").exists()
        assert duty in duties.my_duties(world[who])


def test_branch_limits(world):
    with pytest.raises(duties.DutyError):
        _duty(world, actor="sup", position="worker_b")  # another supervisor's branch
    with pytest.raises(duties.DutyError):
        _duty(world, actor="sup", position="head_a")  # own post is not "below"
    with pytest.raises(duties.DutyError):
        _duty(world, actor="worker", position="worker_a")  # no duty.assign
    assert _duty(world, actor="mgr", position="worker_b")  # the manager's branch covers both


def test_duty_for_one_person_of_the_post(world):
    duty = _duty(world, person=world["worker2"])
    assert duty in duties.my_duties(world["worker2"])
    assert duty not in duties.my_duties(world["worker"])
    with pytest.raises(duties.DutyError):
        _duty(world, person=world["worker_b"])  # not in this post


def test_ack_versions_and_history(world):
    duty = _duty(world)
    assert duties.needs_ack(world["worker"], duty)
    assert duties.acknowledge(world["worker"], duty) is True
    assert duties.acknowledge(world["worker"], duty) is False  # double press
    assert not duties.needs_ack(world["worker"], duty)
    duty = duties.save_duty(
        world["sup"], world["worker_a"], duties.DutyData(title="چک‌لیست جدید", frequency="daily"), duty
    )
    assert duty.version == 2 and duties.needs_ack(world["worker"], duty)
    unchanged = duties.save_duty(
        world["sup"], world["worker_a"], duties.DutyData(title="چک‌لیست جدید", frequency="daily"), duty
    )
    assert unchanged.version == 2
    actions = [e.action for e in duties.history(duty)]
    assert actions == ["duty.changed", "duty.acknowledged", "duty.created"]
    with pytest.raises(duties.DutyError):
        duties.acknowledge(world["worker_b"], duty)  # not his duty


def test_unacknowledged_report(world):
    duty = _duty(world)
    duties.acknowledge(world["worker"], duty)
    missing = duties.unacknowledged(world["sup"])
    assert [(m.duty.pk, m.person.pk) for m in missing] == [(duty.pk, world["worker2"].pk)]
    assert duties.unacknowledged(world["sup_b"]) == []


def test_unacknowledged_goes_to_supervisor_through_the_engine(world):
    duty = _duty(world)
    duties.acknowledge(world["worker"], duty)
    later = duty.updated_at + escalation.timedelta(minutes=1441)
    escalation.run(now=later)
    assert Notification.objects.filter(person=world["sup"], kind="duty.unacknowledged").count() == 1
    from shift.models import DelayRecord

    record = DelayRecord.objects.get(kind="ack_late")
    assert record.person_id == world["worker2"].pk
    duties.acknowledge(world["worker2"], duty)
    escalation.run(now=later + escalation.timedelta(minutes=1))
    record.refresh_from_db()
    assert record.actual_at is not None


def test_deactivate_and_reactivate(world):
    duty = _duty(world)
    duties.set_active(world["sup"], duty, False)
    assert duty not in duties.my_duties(world["worker"])
    duty = duties.set_active(world["sup"], duty, True)
    assert duty.version == 2
    with pytest.raises(duties.DutyError):
        duties.set_active(world["sup_b"], duty, False)
    assert PositionDuty.objects.filter(pk=duty.pk).exists()  # never deleted


def test_duty_pages(login_as, world):
    duty = _duty(world)
    c = login_as(world["worker"])
    assert "چک‌لیست روزانه واحد" in c.get("/duties/").content.decode()
    c.post(f"/duties/{duty.pk}/ack/")
    assert DutyAck.objects.filter(duty=duty, person=world["worker"]).exists()
    assert c.get("/duties/team/").status_code == 403
    s = login_as(world["sup"])
    html = s.get("/duties/team/").content.decode()
    assert world["worker2"].full_name in html  # not acknowledged yet
    r = s.post(
        "/duties/new/",
        {"position": world["worker_a"].pk, "title": "پاسخ به درخواست‌های ارجاعی", "frequency": "none"},
    )
    assert r.status_code == 302
    assert s.get(f"/duties/new/?position={world['worker_b'].pk}").status_code == 404
    r = s.post(f"/duties/{duty.pk}/edit/", {"title": "چک‌لیست تازه", "frequency": "shift_start"})
    duty.refresh_from_db()
    assert duty.title == "چک‌لیست تازه" and duty.version == 2
    assert "تاریخچه تغییرات" in s.get(f"/duties/{duty.pk}/edit/").content.decode()


# --- colleagues -----------------------------------------------------------------------------------


def test_same_unit_is_automatic(world):
    names = {e.person.pk for e in colleagues.my_colleagues(world["worker"])}
    assert world["worker2"].pk in names
    with pytest.raises(colleagues.ColleagueError):
        colleagues.request(world["worker"], world["worker2"])


def test_cross_unit_needs_both_supervisors_when_set(world):
    from core.config import set_setting

    set_setting("colleague.other_side_approval", True, actor=None)
    row = colleagues.request(world["worker"], world["repairer"])
    assert row.status == "pending" and row.needs_other_approval
    assert Notification.objects.filter(person=world["sup"], kind="colleague.request").exists()
    assert Notification.objects.filter(person=world["mhead"], kind="colleague.request").exists()
    assert colleagues.request(world["worker"], world["repairer"]).pk == row.pk  # idempotent
    with pytest.raises(colleagues.ColleagueError):
        colleagues.decide(world["sup_b"], row, True)  # supervisor of neither side
    row = colleagues.decide(world["sup"], row, True)
    assert row.status == "pending" and row.approved_by_id == world["sup"].pk
    assert not colleagues.is_colleague(world["worker"], world["repairer"])
    row = colleagues.decide(world["mhead"], row, True)
    assert row.status == "approved"
    assert colleagues.is_colleague(world["worker"], world["repairer"])
    assert colleagues.is_colleague(world["repairer"], world["worker"])
    assert Notification.objects.filter(person=world["repairer"], kind="colleague.approved").exists()


def test_own_supervisor_is_enough_by_default(world):
    """2026-12-15 owner: once my supervisor approves, the colleague is added (no second wait)."""
    row = colleagues.request(world["worker"], world["repairer"])
    assert row.status == "pending" and not row.needs_other_approval
    assert not Notification.objects.filter(person=world["mhead"], kind="colleague.request").exists()
    with pytest.raises(colleagues.ColleagueError):
        colleagues.decide(world["mhead"], row, True)  # the other side does not decide any more
    row = colleagues.decide(world["sup"], row, True)
    assert row.status == "approved"
    assert colleagues.is_colleague(world["worker"], world["repairer"])


def test_old_two_sided_request_settles_after_own_approval(world):
    from core.config import set_setting

    set_setting("colleague.other_side_approval", True, actor=None)
    row = colleagues.decide(world["sup"], colleagues.request(world["worker"], world["repairer"]), True)
    assert row.status == "pending"
    set_setting("colleague.other_side_approval", False, actor=None)
    colleagues.settle(world["worker"])
    row.refresh_from_db()
    assert row.status == "approved" and colleagues.is_colleague(world["worker"], world["repairer"])


def test_reject_and_ask_again(world):
    row = colleagues.request(world["worker"], world["repairer"])
    row = colleagues.decide(world["sup"], row, False)
    assert row.status == "rejected"
    assert Notification.objects.filter(person=world["worker"], kind="colleague.rejected").exists()
    again = colleagues.request(world["worker"], world["repairer"])
    assert again.pk == row.pk and again.status == "pending" and again.approved_by_id is None


def test_colleague_gives_no_extra_visibility(world):
    from work import flow

    row = colleagues.request(world["worker"], world["repairer"])
    colleagues.decide(world["sup"], row, True)
    req = flow.submit(world["worker_b"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    from work.request_views import visible

    assert not visible(world["worker"], "kh_can_see_request", req.pk)


def test_request_via_one_time_link(world):
    created = invites.create_invite(
        actor=world["worker"],
        purpose=InvitePurpose.ADD_COLLEAGUE,
        target_type="person",
        target_id=str(world["worker"].pk),
    )
    link, invite_request = invites.use_invite(created.token, world["repairer"])
    assert invite_request is not None
    row = colleagues.my_requests(world["worker"])[0]
    assert row.colleague_id == world["repairer"].pk and row.via_link_id == link.pk
    colleagues.decide(world["sup"], row, True)
    colleagues.decide(world["mhead"], row, True)
    assert InviteRequest.objects.get(pk=invite_request.pk).status == "approved"


def test_colleague_pages(login_as, world):
    c = login_as(world["worker"])
    html = c.get(f"/colleagues/?q={world['repairer'].first_name}").content.decode()
    assert world["worker2"].full_name in html  # same unit, automatic
    c.post("/colleagues/", {"person": world["repairer"].pk})
    row = colleagues.my_requests(world["worker"])[0]
    s = login_as(world["sup"])
    assert "درخواست‌های همکار منتظر تأیید شما" in s.get("/colleagues/").content.decode()
    s.post(f"/colleagues/{row.pk}/decide/", {"decision": "approve"})
    m = login_as(world["mhead"])
    m.post(f"/colleagues/{row.pk}/decide/", {"decision": "approve"})
    row.refresh_from_db()
    assert row.status == "approved"


def test_new_duty_page_opens_and_saves(world: Any, login_as: Any) -> None:
    from org.models import PermissionTemplate

    w = world
    pos = w["head_a"]
    pos.template = PermissionTemplate.objects.get(code="supervisor")
    pos.save()
    from org.access import clear_cache

    clear_cache(w["sup"])
    client = login_as(w["sup"])
    page = client.get(f"/duties/new/?position={w['worker_a'].pk}")
    assert page.status_code == 200
    done = client.post(
        "/duties/new/", {"position": w["worker_a"].pk, "title": "بازدید روزانه", "frequency": "daily"}
    )
    assert done.status_code == 302


def test_duty_for_a_person_with_dates_received_then_finished(world: Any, login_as: Any) -> None:
    from datetime import timedelta

    from django.utils import timezone

    today = timezone.localdate()
    duty = _duty(world, person=world["worker"], due_on=today + timedelta(days=3), note="با دستکش ایمنی")
    assert duty.starts_on == today  # empty start = the day it is sent
    with pytest.raises(duties.DutyError, match="دریافت شد"):
        duties.finish(world["worker"], duty)  # «اتمام» only after «دریافت شد»
    client = login_as(world["worker"])
    page = client.get("/duties/").content.decode()
    assert "دریافت شد" in page and "توضیحات تکمیلی" in page and "مهلت اتمام" in page
    client.post(f"/duties/{duty.pk}/ack/")
    assert "اتمام انجام کار" in client.get("/duties/").content.decode()
    client.post(f"/duties/{duty.pk}/done/", {"note": "انجام شد"})
    ack = DutyAck.objects.get(duty=duty, person=world["worker"])
    assert ack.done_at is not None and ack.done_note == "انجام شد"
    assert Notification.objects.filter(person=world["sup"], kind="duty.done").exists()
    duties.finish(world["worker"], duty)  # idempotent
    with pytest.raises(duties.DutyError):
        _duty(world, title="بد", due_on=today - timedelta(days=1))  # deadline before start


def test_late_duty_is_marked(world: Any) -> None:
    from datetime import timedelta

    from django.utils import timezone

    today = timezone.localdate()
    duty = _duty(
        world, person=world["worker"], starts_on=today - timedelta(days=5), due_on=today - timedelta(days=1)
    )
    assert duties.is_late(duty, None)
    duties.acknowledge(world["worker"], duty)
    rows = duties.holder_status(duty)
    assert rows[0][0] == world["worker"] and rows[0][1] is not None


def test_colleague_page_live_search_and_message_button(world, login_as):
    c = login_as(world["worker"])
    html = c.get("/colleagues/").content.decode()
    assert (
        'hx-get="/colleagues/"' in html
        and "/chat/dm/" in html
        and "disabled" not in html.split("همکاران من")[1][:2000]
    )
    found = c.get(
        "/colleagues/", {"q": world["repairer"].first_name}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert 'id="kh-col-results"' in found and f'value="{world["repairer"].pk}"' in found
