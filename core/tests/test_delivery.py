"""Step 2.6: notification service (bell, Web Push, urgent SMS, mute, quiet hours, no sensitive content)."""

from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone

from core import delivery
from core.delivery import MockPushProvider
from core.models import Notification, NotificationPref, PushSubscription, SmsLog
from core.notifications import KINDS, notify
from core.tasks import deliver_notification
from core.tests.test_rls import as_app
from identity.sms import MockSmsProvider
from org.models import Shift

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_outboxes():
    MockPushProvider.OUTBOX.clear()
    MockPushProvider.fail_next = 0
    MockPushProvider.gone.clear()
    MockSmsProvider.OUTBOX.clear()
    yield
    MockPushProvider.OUTBOX.clear()
    MockSmsProvider.OUTBOX.clear()


@pytest.fixture
def person(make_person):
    p = make_person(phone="09120000000")
    PushSubscription.objects.create(person=p, endpoint="https://push.example/a", p256dh="k", auth="a")
    return p


def _note(person, kind="task.assigned", **kw):
    with transaction.atomic():
        return notify(person, kind, ref_type="work.task", ref_id=7, **kw)


def _day_shift(person, start, end, crosses=False):
    shift = Shift.objects.create(name=f"s{start}", start_time=start, end_time=end, crosses_midnight=crosses)
    person.shift = shift
    person.save()
    return shift


def _local(h, m=0):
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime.combine(timezone.localdate(), time(h, m)), tz)


# --- no sensitive content ------------------------------------------------------------------------


def test_catalogue_titles_are_fixed_text():
    for code, kind in KINDS.items():
        assert "{" not in kind.title and "%" not in kind.title, code
        assert kind.url.startswith("/"), code


def test_notify_accepts_no_free_text(person):
    with pytest.raises(TypeError), transaction.atomic():
        notify(person, "task.assigned", title="secret letter body")
    with pytest.raises(ValueError):
        _note(person, kind="made.up")


def test_push_and_sms_carry_only_title_and_link(person, settings, django_capture_on_commit_callbacks):
    settings.SITE_URL = "https://kh.example"
    note = _note(person, kind="request.incident")  # urgent
    with django_capture_on_commit_callbacks(execute=True):
        deliver_notification(note.pk)
    (push,) = MockPushProvider.OUTBOX
    assert set(push.payload) == {"title", "body", "url", "tag", "silent"}
    assert push.payload["body"] == KINDS["request.incident"].title
    assert push.payload["url"] == f"/requests/{note.ref_id}/"
    (sms,) = MockSmsProvider.OUTBOX
    assert sms.text == f"MCW: {KINDS['request.incident'].title}\nhttps://kh.example/requests/7/"
    # nothing that looks like a name, a phone number or a national id
    for text in (sms.text, json.dumps(push.payload, ensure_ascii=False)):
        assert person.first_name not in text and person.last_name not in text
        assert not re.search(r"\d{10}", text)


# --- decisions -----------------------------------------------------------------------------------


def test_important_on_shift_is_pushed_without_sms(person):
    note = _note(person)
    assert delivery.decide(note) == delivery.Decision(True, False, "normal")
    deliver_notification(note.pk)
    assert len(MockPushProvider.OUTBOX) == 1 and MockSmsProvider.OUTBOX == []
    note.refresh_from_db()
    assert note.push_sent_at is not None


def test_quiet_outside_shift(person):
    _day_shift(person, time(7), time(15))
    note = _note(person)
    assert delivery.decide(note, _local(10)).push is True
    assert delivery.decide(note, _local(20)).reason == "quiet"


def test_urgent_breaks_quiet_hours_and_sends_sms(person):
    _day_shift(person, time(7), time(15))
    note = _note(person, kind="request.incident")
    decision = delivery.decide(note, _local(23))
    assert decision.push and decision.sms


def test_night_shift_crossing_midnight(person):
    _day_shift(person, time(22), time(6), crosses=True)
    note = _note(person)
    assert delivery.decide(note, _local(23)).push is True
    assert delivery.decide(note, _local(3)).push is True
    assert delivery.decide(note, _local(12)).reason == "quiet"


def test_quiet_setting_off_lets_everything_through(person):
    from core.config import set_setting

    _day_shift(person, time(7), time(15))
    set_setting("notify.quiet_outside_shift", False, actor=None)
    note = _note(person)
    assert delivery.decide(note, _local(20)).push is True
    NotificationPref.objects.create(person=person, kind="task.assigned", quiet_outside_shift=True)
    assert delivery.decide(note, _local(20)).reason == "quiet"


def test_mute_a_kind_but_never_urgent(person):
    NotificationPref.objects.create(person=person, kind="task.assigned", muted=True)
    NotificationPref.objects.create(person=person, kind="request.incident", muted=True)
    assert delivery.decide(_note(person)).reason == "muted"
    assert delivery.decide(_note(person, kind="request.incident")).push is True


def test_quiet_notification_stays_in_app(person):
    shift_start = (timezone.localtime() + timedelta(hours=3)).time().replace(second=0, microsecond=0)
    shift_end = (timezone.localtime() + timedelta(hours=4)).time().replace(second=0, microsecond=0)
    _day_shift(person, shift_start, shift_end, crosses=shift_end < shift_start)
    note = _note(person)
    assert deliver_notification(note.pk) == "quiet"
    assert MockPushProvider.OUTBOX == []
    assert Notification.objects.filter(pk=note.pk, read_at__isnull=True).exists()


# --- sending -------------------------------------------------------------------------------------


def test_after_commit_delivery(person, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        _note(person)
    assert len(MockPushProvider.OUTBOX) == 1


def test_retry_only_failed_devices(person, django_capture_on_commit_callbacks):
    PushSubscription.objects.create(person=person, endpoint="https://push.example/b", p256dh="k", auth="a")
    MockPushProvider.fail_next = 1
    note = _note(person)
    with django_capture_on_commit_callbacks(execute=True):
        assert deliver_notification(note.pk) == "retrying"
    endpoints = sorted(p.endpoint for p in MockPushProvider.OUTBOX)
    assert len(endpoints) == 2 and len(set(endpoints)) == 2  # no device got it twice


def test_urgent_sms_is_kept_when_push_must_retry(person, django_capture_on_commit_callbacks):
    MockPushProvider.fail_next = 1
    note = _note(person, kind="request.incident")
    with django_capture_on_commit_callbacks(execute=True):
        deliver_notification(note.pk)
    assert SmsLog.objects.filter(person=person, kind="urgent").count() == 1
    assert len(MockSmsProvider.OUTBOX) == 1


def test_gone_endpoint_is_switched_off(person):
    MockPushProvider.gone.add("https://push.example/a")
    deliver_notification(_note(person).pk)
    assert PushSubscription.objects.get(endpoint="https://push.example/a").is_active is False


def test_web_push_provider_is_off_without_keys(person, settings):
    settings.VAPID_PRIVATE_KEY = ""
    sub = PushSubscription.objects.get(person=person)
    delivery.WebPushProvider().send(sub, {"title": "x"}, urgent=False)  # no network call


# --- pages ---------------------------------------------------------------------------------------


def test_bell_page_counter_and_mark_read(login_as, person):
    note = _note(person, kind="announcement.new")
    _note(person, kind="system.health")
    work = _note(person)  # task.assigned: listed on «کارها», not under the bell
    c = login_as(person)
    html = c.get("/notifications/").content.decode()
    assert KINDS["announcement.new"].title in html and "۲ تازه" in html
    assert KINDS["task.assigned"].title not in html
    r = c.post(f"/notifications/{note.pk}/open/")
    assert r.status_code == 302 and r["Location"] == "/announcements/7/"
    note.refresh_from_db()
    assert note.read_at is not None
    c.post("/notifications/read-all/")
    assert list(Notification.objects.filter(person=person, read_at__isnull=True)) == [work]
    r = c.post(f"/notifications/{work.pk}/open/")
    assert r["Location"] == "/dashboard/#task-7"


def test_dismiss_marks_read_and_only_own(login_as, person, make_person):
    mine, theirs = _note(person, kind="announcement.new"), _note(make_person(), kind="announcement.new")
    c = login_as(person)
    r = c.post(f"/notifications/{mine.pk}/dismiss/", HTTP_HX_REQUEST="true")
    assert r.status_code == 200 and r.content == b""
    c.post(f"/notifications/{theirs.pk}/dismiss/")
    mine.refresh_from_db()
    theirs.refresh_from_db()
    assert mine.read_at is not None and theirs.read_at is None
    html = c.get("/notifications/").content.decode()
    assert "همه را دیده‌اید" in html and "اعلان‌های خوانده‌شده" in html


def test_cannot_open_someone_elses_notification(login_as, person, make_person):
    other = make_person()
    note = _note(other)
    c = login_as(person)
    assert c.post(f"/notifications/{note.pk}/open/").status_code == 404


def test_preferences_page_saves_and_hides_urgent(login_as, person):
    c = login_as(person)
    html = c.get("/notifications/settings/").content.decode()
    assert KINDS["task.assigned"].title in html
    assert KINDS["request.incident"].title not in html
    c.post("/notifications/settings/", {"muted": ["task.done"], "quiet": ["task.assigned"]})
    assert NotificationPref.objects.get(person=person, kind="task.done").muted
    assert NotificationPref.objects.get(person=person, kind="task.assigned").quiet_outside_shift
    c.post("/notifications/settings/", {"muted": ["request.incident"]})  # urgent ignored
    assert not NotificationPref.objects.filter(kind="request.incident").exists()


def test_push_subscribe_and_unsubscribe(login_as, make_person):
    p = make_person()
    c = login_as(p)
    body = {"endpoint": "https://push.example/z", "keys": {"p256dh": "pk", "auth": "au"}}
    assert c.post("/notifications/push/subscribe/", json.dumps(body), content_type="application/json").json()[
        "ok"
    ]
    assert PushSubscription.objects.get(endpoint=body["endpoint"]).person_id == p.pk
    bad = {"endpoint": "http://insecure", "keys": {"p256dh": "a", "auth": "b"}}
    assert (
        c.post("/notifications/push/subscribe/", json.dumps(bad), content_type="application/json").status_code
        == 400
    )
    c.post(
        "/notifications/push/unsubscribe/",
        json.dumps({"endpoint": body["endpoint"]}),
        content_type="application/json",
    )
    assert PushSubscription.objects.get(endpoint=body["endpoint"]).is_active is False


def test_rls_hides_other_peoples_notifications(person, make_person):
    other = make_person()
    _note(person)
    _note(other)
    with as_app(person.pk), connection.cursor() as cur:
        cur.execute("SELECT DISTINCT person_id FROM notifications")
        assert {r[0] for r in cur.fetchall()} == {person.pk}
        cur.execute("SELECT count(*) FROM push_subscriptions WHERE person_id <> %s", [person.pk])
        assert cur.fetchone()[0] == 0


def test_install_page_and_invitation(login_as, person):
    c = login_as(person)
    page = c.get("/install/").content.decode()
    assert "Add to Home Screen" in page and 'id="kh-push"' in page and "kh-install.js" in page
    assert 'id="kh-install"' in c.get("/me/").content.decode()
