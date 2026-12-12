"""Step 3.4: public announcement channel."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from chat import announcements as svc
from chat.models import Announcement, AnnouncementPoster
from chat.services import ChatError
from core.models import ActivityEvent, Notification
from core.tests.test_rls import as_app

pytestmark = pytest.mark.django_db


@pytest.fixture
def ann_world(world, admin_person):
    return {**world, "admin": admin_person}


def _new(**kw):
    return svc.NewAnnouncement(
        title=kw.pop("title", "تغییر ساعت شیفت"), body=kw.pop("body", "متن کامل"), **kw
    )


def test_ordinary_user_cannot_post(ann_world, login_as):
    with pytest.raises(ChatError):
        svc.publish(ann_world["worker"], _new())
    resp = login_as(ann_world["worker"]).post("/announcements/new/", {"title": "x", "body": "y"}, follow=True)
    assert not Announcement.objects.exists()
    assert "ارسال اعلان" not in resp.content.decode()  # no compose form for ordinary users


def test_admin_posts_everyone_reads_and_is_notified(ann_world):
    ann = svc.publish(ann_world["admin"], _new(level="urgent"))
    assert svc.get(ann_world["worker"], ann.pk) == ann
    note = Notification.objects.filter(kind="announcement.new", person=ann_world["worker"]).get()
    assert note.level == "urgent" and "متن" not in note.title


def test_grant_is_logged_revocable_and_not_transferable(ann_world):
    row = svc.grant(ann_world["admin"], ann_world["mgr"], reason="مدیر HSE")
    assert ActivityEvent.objects.filter(action="announce.grant", object_id=str(row.pk)).exists()
    svc.publish(ann_world["mgr"], _new())
    with pytest.raises(ChatError):  # a grantee cannot grant
        svc.grant(ann_world["mgr"], ann_world["sup"])
    svc.revoke(ann_world["admin"], row)
    assert ActivityEvent.objects.filter(action="announce.revoke").exists()
    with pytest.raises(ChatError):
        svc.publish(ann_world["mgr"], _new())


def test_temporary_grant_expires(ann_world):
    row = svc.grant(ann_world["admin"], ann_world["mgr"], to_at=timezone.now() + timedelta(hours=1))
    assert svc.can_post(ann_world["mgr"])
    AnnouncementPoster.objects.filter(pk=row.pk).update(to_at=timezone.now() - timedelta(seconds=1))
    assert not svc.can_post(ann_world["mgr"])


def test_unit_targeting_and_rls(ann_world):
    ann = svc.publish(ann_world["admin"], _new(unit_ids=[ann_world["maint"].pk]))
    with pytest.raises(ChatError):
        svc.get(ann_world["worker"], ann.pk)
    assert svc.get(ann_world["repairer"], ann.pk) == ann
    with as_app(ann_world["worker"].pk) as cur:
        cur.execute("SELECT count(*) FROM announcements")
        assert cur.fetchone()[0] == 0
    with as_app(ann_world["repairer"].pk) as cur:
        cur.execute("SELECT count(*) FROM announcements")
        assert cur.fetchone()[0] == 1


def test_read_ack_unread_list_and_reminders(ann_world, login_as):
    ann = svc.publish(ann_world["admin"], _new(requires_read_ack=True, unit_ids=[ann_world["maint"].pk]))
    svc.opened(ann_world["repairer"], ann)  # opening is not «خواندم» when confirmation is required
    read, unread = svc.read_report(ann)
    assert read == [] and {p.pk for p in unread} == {
        ann_world["mhead"].pk,
        ann_world["repairer"].pk,
        ann_world["repairer2"].pk,
    }
    page = login_as(ann_world["repairer"]).get("/dashboard/").content.decode()
    assert "خواندم" in page and ann.title in page
    login_as(ann_world["repairer"]).post(f"/announcements/{ann.pk}/read/", {"next": "/dashboard/"})
    read, unread = svc.read_report(ann)
    assert [p.pk for p, _at in read] == [ann_world["repairer"].pk]
    # reminders go only to those who have not read, at most announce.reminder_max times
    later = timezone.now() + timedelta(hours=25)
    assert svc.send_reminders(later) == 2
    assert svc.send_reminders(later) == 0  # not again within the gap
    assert svc.send_reminders(later + timedelta(hours=25)) == 2
    assert not Notification.objects.filter(
        kind="announcement.reminder", person=ann_world["repairer"]
    ).exists()


def test_comments_closed_unless_enabled(ann_world):
    closed = svc.publish(ann_world["admin"], _new())
    with pytest.raises(ChatError):
        svc.comment(ann_world["worker"], closed, "نظر")
    svc.react(ann_world["worker"], closed, "👍")  # reactions are always allowed
    opened = svc.publish(ann_world["admin"], _new(allow_comments=True))
    svc.comment(ann_world["worker"], opened, "نظر من")
    assert opened.comments.count() == 1


def test_posters_page_only_for_granters(ann_world, login_as):
    assert login_as(ann_world["worker"]).get("/announcements/posters/").status_code in (302, 403)
    resp = login_as(ann_world["admin"]).post(
        "/announcements/posters/", {"people": [ann_world["mgr"].pk], "to": ""}
    )
    assert resp.status_code == 302 and AnnouncementPoster.objects.filter(person=ann_world["mgr"]).exists()
