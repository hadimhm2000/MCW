"""Messenger core (step 3.1): sending, idempotency, edits, threads, reactions, read state, search."""

from __future__ import annotations

import uuid

import pytest

from chat import services
from chat.models import ChannelKind, MemberRole, Mention, Message, MessageVersion
from core.models import ActivityEvent, Notification

pytestmark = pytest.mark.django_db


def test_supervisor_creates_channel_worker_cannot(chat):
    with pytest.raises(services.ChatError):
        services.create_channel(chat["worker"], None, "کانال من")
    with pytest.raises(services.ChatError):
        services.create_space(chat["worker"], "فضای من")
    assert services.create_space(chat["sup"], "فضای دوم").owner == chat["sup"]


def test_duplicate_send_stores_once(chat):
    cu = uuid.uuid4()
    first, created = services.send(chat["worker"], chat["room"], "سلام", cu)
    again, created_again = services.send(chat["worker"], chat["room"], "سلام", cu)
    assert created and not created_again and first.pk == again.pk
    assert Message.objects.filter(client_uuid=cu).count() == 1
    with pytest.raises(services.ChatError):  # someone else cannot reuse the id
        services.send(chat["worker2"], chat["room"], "x", cu)


def test_non_member_cannot_read_or_post(chat, login_as):
    services.send(chat["worker"], chat["room"], "متن", uuid.uuid4())
    with pytest.raises(services.ChatError):
        services.get_room(chat["worker_b"], chat["room"])
    with pytest.raises(services.ChatError):
        services.send(chat["worker_b"], chat["room"], "نفوذ", uuid.uuid4())
    assert services.since(chat["worker_b"], 0) == []
    resp = login_as(chat["worker_b"]).get(f"/chat/{chat['room']}/")
    assert resp.status_code == 404 and "متن" not in resp.content.decode()


def test_member_page_shows_messages(chat, login_as):
    services.send(chat["worker"], chat["room"], "بلبرینگ لازم است", uuid.uuid4())
    page = login_as(chat["worker2"]).get(f"/chat/{chat['room']}/").content.decode()
    assert "بلبرینگ لازم است" in page
    assert "ویدیو تا ۳۰ ثانیه · ویس تا ۳ دقیقه · عکس تا ۱۰ مگابایت · فایل تا ۱۰ مگابایت" in page
    assert "اعضا — ۳" in page


def test_read_only_and_announce_only(chat):
    services.add_channel_member(chat["sup"], chat["channel"], chat["worker2"], MemberRole.READ_ONLY)
    with pytest.raises(services.ChatError):
        services.send(chat["worker2"], chat["room"], "x", uuid.uuid4())
    ann = services.create_channel(chat["sup"], chat["space"], "اعلان‌های واحد", kind=ChannelKind.ANNOUNCE_ONLY)
    services.add_channel_member(chat["sup"], ann, chat["worker"])
    with pytest.raises(services.ChatError):
        services.send(chat["worker"], f"c{ann.pk}", "x", uuid.uuid4())
    services.send(chat["sup"], f"c{ann.pk}", "اطلاعیه", uuid.uuid4())


def test_edit_and_delete_keep_previous_version(chat):
    msg, _ = services.send(chat["worker"], chat["room"], "نسخه اول", uuid.uuid4())
    with pytest.raises(services.ChatError):
        services.edit(chat["worker2"], msg.pk, "دستکاری")
    services.edit(chat["worker"], msg.pk, "نسخه دوم")
    services.delete(chat["worker"], msg.pk)
    msg.refresh_from_db()
    assert msg.deleted_at and msg.body == ""
    assert list(MessageVersion.objects.filter(message=msg).order_by("id").values_list("body", "reason")) == [
        ("نسخه اول", "edit"),
        ("نسخه دوم", "delete"),
    ]


def test_threads_reactions_pins(chat):
    root, _ = services.send(chat["worker"], chat["room"], "سؤال", uuid.uuid4())
    reply, _ = services.send(chat["worker2"], chat["room"], "پاسخ", uuid.uuid4(), parent_id=root.pk)
    deeper, _ = services.send(chat["sup"], chat["room"], "پاسخ دوم", uuid.uuid4(), parent_id=reply.pk)
    assert deeper.parent_id == reply.pk  # 2026-12-15: replies quote the message itself (like Telegram)
    room = services.get_room(chat["sup"], chat["room"])
    assert [m.pk for m in services.history(chat["sup"], room)] == [root.pk, reply.pk, deeper.pk]
    quotes = services.quotes_of([reply, deeper])
    assert quotes[reply.pk]["text"] == "سؤال" and quotes[deeper.pk]["id"] == reply.pk
    assert services.as_payload(deeper)["quote"]["text"] == "پاسخ"
    assert services.react(chat["worker2"], root.pk, "👍") is True
    assert services.react(chat["worker2"], root.pk, "👍") is False
    with pytest.raises(services.ChatError):
        services.pin(chat["worker"], root.pk)  # members cannot pin in a channel
    services.pin(chat["sup"], root.pk)
    assert [m.pk for m in services.pinned(room)] == [root.pk]


def test_read_receipts_and_unread(chat):
    m1, _ = services.send(chat["worker"], chat["room"], "یک", uuid.uuid4())
    services.send(chat["worker"], chat["room"], "دو", uuid.uuid4())
    assert services.unread_by_room(chat["worker2"])[chat["room"]] == 2
    assert services.unread_total(chat["worker2"]) == 2 and services.unread_total(chat["worker"]) == 0
    services.mark_read(chat["worker2"], chat["room"], m1.pk)
    assert services.unread_by_room(chat["worker2"])[chat["room"]] == 1
    assert services.unread_total(chat["worker2"]) == 1
    assert chat["worker2"] in services.read_by(m1)


def test_notifications_carry_no_content(chat):
    services.send(chat["worker"], chat["room"], "بدون اشاره", uuid.uuid4())
    assert not Notification.objects.filter(kind__startswith="chat.").exists()
    services.send(chat["worker"], chat["room"], "سرپرست ببیند", uuid.uuid4(), mentions=[chat["sup"].pk])
    note = Notification.objects.get(kind="chat.mention")
    assert note.person == chat["sup"] and "ببیند" not in note.title
    dm = services.open_dm(chat["worker"], chat["repairer"])
    services.send(chat["worker"], f"v{dm.pk}", "سلام", uuid.uuid4())
    assert Notification.objects.filter(kind="chat.direct", person=chat["repairer"]).count() == 1


def test_mute_and_dnd_silence_except_urgent(chat):
    from datetime import timedelta

    from django.utils import timezone

    dm = services.open_dm(chat["worker"], chat["repairer"])
    room = f"v{dm.pk}"
    services.set_dnd(chat["repairer"], timezone.now() + timedelta(hours=1))
    services.send(chat["worker"], room, "عادی", uuid.uuid4())
    assert not Notification.objects.filter(person=chat["repairer"]).exists()
    services.send(chat["worker"], room, "فوری", uuid.uuid4(), urgent=True)
    assert Notification.objects.get(person=chat["repairer"]).level == "urgent"
    services.set_dnd(chat["repairer"], None)
    services.set_mute(chat["repairer"], room, timezone.now() + timedelta(hours=1))
    services.send(chat["worker"], room, "دوباره", uuid.uuid4())
    assert Notification.objects.filter(person=chat["repairer"]).count() == 1


def test_open_dm_reuses_conversation(chat):
    a = services.open_dm(chat["worker"], chat["repairer"])
    b = services.open_dm(chat["repairer"], chat["worker"])
    assert a.pk == b.pk


def test_small_group_limit(chat):
    with pytest.raises(services.ChatError):
        services.create_group(chat["worker"], "گروه", [chat["worker2"]])
    conv = services.create_group(chat["worker"], "تیم", [chat["worker2"], chat["repairer"]])
    assert sorted(services.room_member_ids(services.get_room(chat["worker"], f"v{conv.pk}"))) == sorted(
        [chat["worker"].pk, chat["worker2"].pk, chat["repairer"].pk]
    )


def test_persian_search(chat):
    services.send(chat["worker"], chat["room"], "موتور خشک‌کن شماره ۱ را بررسی کردم", uuid.uuid4())
    assert len(services.search(chat["worker2"], "خشک‌کن")) == 1
    assert len(services.search(chat["worker2"], "شماره 1")) == 1  # digits normalized
    assert len(services.search(chat["worker_b"], "خشک‌کن")) == 0


def test_mentions_only_for_members(chat):
    msg, _ = services.send(
        chat["worker"], chat["room"], "@", uuid.uuid4(), mentions=[chat["worker_b"].pk, chat["sup"].pk]
    )
    assert list(Mention.objects.filter(message=msg).values_list("person_id", flat=True)) == [chat["sup"].pk]


def test_audit_has_no_message_text(chat):
    services.send(chat["worker"], chat["room"], "راز کارخانه", uuid.uuid4())
    for ev in ActivityEvent.objects.filter(action__startswith="chat."):
        assert "راز" not in str(ev.after) and "راز" not in str(ev.before)


def test_dashboard_feed_and_offline_send(chat, login_as):
    from core import offline

    cu = uuid.uuid4()
    for _ in range(2):  # the queue may resend the same action
        result, _dup = offline.apply(
            chat["worker"], cu, "chat_send", {"room": chat["room"], "body": "آفلاین"}
        )
        assert result.status == "applied"
    assert Message.objects.filter(client_uuid=cu).count() == 1
    page = login_as(chat["worker2"]).get("/dashboard/").content.decode()
    assert "هماهنگی شیفت" in page


def test_new_direct_message_by_name(chat, login_as):
    """2026-12-15 owner: write to one person without making a group: type the name, tap, chat."""
    c = login_as(chat["worker"])
    other = chat["sup"]
    html = c.get("/chat/dm/search/", {"q": other.first_name}).content.decode()
    assert f"/chat/dm/{other.pk}/" in html and 'method="post"' in html
    r = c.post(f"/chat/dm/{other.pk}/")
    assert r.status_code == 302 and r["Location"].startswith("/chat/v")
    page = c.get(r["Location"]).content.decode()
    assert "data-reply-bar" in page and "data-rec" in page and "data-chat-preview" in page
