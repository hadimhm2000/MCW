"""Step 3.2: channel roles, members from the tree or by link, transparent supervisor, admin blindness."""

from __future__ import annotations

import uuid

import pytest
from django.db.utils import ProgrammingError

from chat import services
from chat.models import ChannelMember, MemberRole
from core.tests.test_rls import as_app
from identity import invites
from org.permissions_catalog import PERMISSIONS

pytestmark = pytest.mark.django_db


def test_owner_manages_roles_members_cannot(chat):
    with pytest.raises(services.ChatError):
        services.add_channel_member(chat["worker"], chat["channel"], chat["worker_b"])
    services.add_channel_member(chat["sup"], chat["channel"], chat["worker2"], MemberRole.ADMIN)
    services.add_channel_member(chat["worker2"], chat["channel"], chat["worker_b"])  # channel admin adds
    with pytest.raises(services.ChatError):  # only the owner names admins
        services.add_channel_member(chat["worker2"], chat["channel"], chat["repairer"], MemberRole.ADMIN)
    services.remove_channel_member(chat["sup"], chat["channel"], chat["worker_b"])
    with pytest.raises(services.ChatError):
        services.get_room(chat["worker_b"], chat["room"])
    with pytest.raises(services.ChatError):
        services.remove_channel_member(chat["worker2"], chat["channel"], chat["sup"])  # never the owner


def test_whole_unit_with_one_tap(chat):
    n = services.add_unit(chat["sup"], chat["channel"], chat["maint"].pk)
    assert n == 3
    for key in ("mhead", "repairer", "repairer2"):
        assert ChannelMember.objects.filter(channel=chat["channel"], person=chat[key]).exists()


def test_join_by_invite_link(chat):
    created = services.channel_invite(chat["sup"], chat["channel"])
    with pytest.raises(services.ChatError):
        services.channel_invite(chat["worker"], chat["channel"])
    invites.use_invite(created.token, chat["repairer"])
    assert services.get_room(chat["repairer"], chat["room"]).role == MemberRole.MEMBER
    with pytest.raises(invites.InviteError):  # single use
        invites.use_invite(created.token, chat["repairer2"])


def test_transparent_supervisor_reads_but_cannot_write(chat, login_as):
    services.send(chat["worker"], chat["room"], "گزارش شیفت", uuid.uuid4())
    room = services.get_room(chat["mgr"], chat["room"])  # mgr = upstream of the owner (sup)
    assert room.observer and not services.can_post(room)
    with pytest.raises(services.ChatError):
        services.send(chat["mgr"], chat["room"], "x", uuid.uuid4())
    with as_app(chat["mgr"].pk) as cur:
        cur.execute("SELECT count(*) FROM messages WHERE channel_id = %s", [chat["channel"].pk])
        assert cur.fetchone()[0] == 1
    # members see the banner (text from the design)
    page = login_as(chat["worker"]).get(f"/chat/{chat['room']}/").content.decode()
    assert "ناظر شفاف: مدیر (بالادست مالک کانال) می‌تواند این گفتگو را ببیند." in page
    # the CEO (two levels up) is not an observer
    with pytest.raises(services.ChatError):
        services.get_room(chat["ceo_person"], chat["room"])
    with pytest.raises(ProgrammingError), as_app(chat["mgr"].pk) as cur:
        cur.execute(
            "INSERT INTO messages (channel_id, sender_id, body, search_text, kind, urgent, created_at, client_uuid)"
            " VALUES (%s, %s, 'x', 'x', 'text', false, now(), %s)",
            [chat["channel"].pk, chat["mgr"].pk, str(uuid.uuid4())],
        )


def test_admin_cannot_read_chat(chat, admin_person, login_as):
    services.send(chat["worker"], chat["room"], "محرمانه", uuid.uuid4())
    assert not any("chat" in key or key.startswith("message.read") for key, _t, _s in PERMISSIONS)
    assert login_as(admin_person).get(f"/chat/{chat['room']}/").status_code == 404
    with as_app(admin_person.pk) as cur:
        cur.execute("SELECT count(*) FROM messages")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM message_versions")
        assert cur.fetchone()[0] == 0


def test_archived_channel_is_read_only(chat):
    with pytest.raises(services.ChatError):
        services.archive_channel(chat["worker"], chat["channel"])
    services.archive_channel(chat["sup"], chat["channel"])
    with pytest.raises(services.ChatError):
        services.send(chat["sup"], chat["room"], "x", uuid.uuid4())
    assert services.get_room(chat["worker"], chat["room"])  # still readable


def test_observer_follows_tree_changes(chat):
    from chat.tasks import refresh_observers

    chat["channel"].observer_position = None
    chat["channel"].save()
    assert refresh_observers() == 1
    chat["channel"].refresh_from_db()
    assert chat["channel"].observer_position_id == chat["manager"].pk


def test_members_from_other_units_show_names(chat, login_as):
    client = login_as(chat["sup"])
    resp = client.post(
        f"/chat/{chat['room']}/members/", {"action": "add", "people": [chat["repairer"].pk], "role": "member"}
    )
    assert resp.status_code == 302
    services.send(chat["repairer"], chat["room"], "قطعه رسید", uuid.uuid4())
    page = client.get(f"/chat/{chat['room']}/").content.decode()
    assert "دعوت با لینک یا QR" in page and "قطعه رسید" in page
    worker_page = login_as(chat["worker"]).get(f"/chat/{chat['room']}/").content.decode()
    assert chat["repairer"].full_name in worker_page and "قطعه رسید" in worker_page
    invite = login_as(chat["sup"]).post(f"/chat/{chat['room']}/invite/", follow=True)
    assert "/i/" in invite.content.decode(), [str(m) for m in invite.context["messages"]]
