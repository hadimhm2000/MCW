"""Step 2.7: «داشبورد من»."""

from __future__ import annotations

import pytest

from core import feeds
from org.models import PositionDuty
from work import dashboard, flow
from work.models import Colleague, Task

pytestmark = pytest.mark.django_db


def _task(world, to="repairer", requester="worker"):
    req = flow.submit(world[requester], flow.NewRequest(rtype=world["repair"], priority="normal"))
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world[to], "repairer")])
    return task


def test_counts_today_late_followup(world):
    t1 = _task(world)
    t2 = _task(world)
    Task.objects.filter(pk=t2.pk).update(is_delayed=True)
    PositionDuty.objects.create(
        position=world["repairer_m"], title="چک‌لیست شروع شیفت", frequency="shift_start"
    )
    PositionDuty.objects.create(position=world["repairer_m"], title="گزارش ماهانه", frequency="monthly")
    board = dashboard.build(world["repairer"])
    assert [t.pk for t in board.today] == [t1.pk]
    assert [t.pk for t in board.late] == [t2.pk]
    assert [d.title for d in board.duties] == ["چک‌لیست شروع شیفت"]
    assert board.counts["today"] == 2 and board.counts["late"] == 1
    # the requester follows both requests, the supervisor follows both tasks
    assert dashboard.build(world["worker"]).counts["follow"] == 2
    assert len(dashboard.build(world["sup"]).follow_tasks) == 2


def test_counts_do_not_leak_between_people(world):
    _task(world)
    other = dashboard.build(world["worker_b"])
    assert other.counts == {"today": 0, "late": 0, "follow": 0, "approvals": 0}


def test_pending_approvals_only_for_the_approver(world):
    flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority="urgent"))
    assert len(dashboard.build(world["sup"]).approvals) == 1
    assert dashboard.build(world["sup_b"]).approvals == []
    assert dashboard.build(world["worker"]).is_supervisor is False


def test_colleagues_include_unit_and_approved_only(world):
    Colleague.objects.create(person=world["worker"], colleague=world["worker2"], status="approved")
    Colleague.objects.create(person=world["worker_b"], colleague=world["worker"], status="approved")
    Colleague.objects.create(person=world["worker"], colleague=world["repairer"], status="pending")
    names = {p.pk for p in dashboard.colleagues(world["worker"])}
    assert {world["worker2"].pk, world["worker_b"].pk} <= names  # same unit is automatic too
    assert world["repairer"].pk not in names  # pending, other unit


def test_page_renders_like_reference(login_as, world):
    _task(world)
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    c = login_as(world["sup"])
    html = c.get("/dashboard/").content.decode()
    for text in (
        "داشبورد من",
        "کارهای امروز",
        "دارای تأخیر",
        "قابل پیگیری",
        "در انتظار تأیید من",
        "تأیید و ارجاع",
        "کارهای دارای تأخیر",
        "کارهای امروز من",
        "پیام‌های شخصی من",
        "اعلان عمومی",
        "همکاران من",
    ):
        assert text in html, text
    # one tap: approve and refer to the suggested people, then back to the dashboard
    r = c.post(f"/requests/{req.pk}/act/", {"action": "approve_refer", "all": "1", "next": "/dashboard/"})
    assert r["Location"] == "/dashboard/"
    req.refresh_from_db()
    assert req.status == "assigned"


def test_bottom_nav_tasks_points_to_dashboard(login_as, world):
    html = login_as(world["worker"]).get("/").content.decode()
    assert 'href="/dashboard/"' in html


def test_feeds_are_filled_through_the_registry(login_as, world):
    from chat.hooks import messages_feed

    html = login_as(world["worker"]).get("/dashboard/").content.decode()
    assert "پیام تازه‌ای ندارید." in html  # the messenger (phase 3) fills the card
    feeds.register(
        "messages", lambda p: feeds.Feed([feeds.FeedItem("علی رضایی", "پیام تازه", "/chat/1/", 2)], 2, True)
    )
    try:
        html = login_as(world["worker"]).get("/dashboard/").content.decode()
        assert "علی رضایی" in html and "/chat/1/" in html
    finally:
        feeds.register("messages", messages_feed)
    with pytest.raises(ValueError):
        feeds.register("made_up", lambda p: feeds.Feed())


def test_unsafe_next_is_ignored(login_as, world):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], priority="normal"))
    c = login_as(world["sup"])
    r = c.post(f"/requests/{req.pk}/act/", {"action": "approve_refer", "next": "https://evil.example/"})
    assert r["Location"] == f"/requests/{req.pk}/"
