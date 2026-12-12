"""Messenger services (map section 9.1). Views, the WebSocket consumer and the offline queue all go
through these functions; PostgreSQL RLS (chat migration 0002) is the second wall behind them.

A "room" is a channel (`c<id>`) or a conversation (`v<id>`). Message content is never logged:
activity events carry only ids and kinds.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone

from chat.models import (
    Channel,
    ChannelKind,
    ChannelMember,
    ChatPreference,
    Conversation,
    ConversationKind,
    ConversationMember,
    MemberRole,
    Mention,
    Message,
    MessageKind,
    MessagePin,
    MessageReaction,
    MessageVersion,
    Space,
)
from core.activity import log_event
from core.notifications import notify
from core.text import normalize_fa
from identity.models import Person
from org.access import can

MAX_BODY = 4000
MAX_GROUP = 12  # a "small group" (map 9.1); larger groups are channels
EMOJIS = ("👍", "✅", "👀", "❤️", "🙏", "⚠️")
_ROOM = re.compile(r"^([cv])(\d+)$")


class ChatError(Exception):
    """A user-facing refusal (Persian message)."""


NOT_FOUND = "گفتگو پیدا نشد."


@dataclass
class Room:
    key: str
    channel: Channel | None = None
    conversation: Conversation | None = None
    member: ChannelMember | ConversationMember | None = None

    @property
    def title(self) -> str:
        if self.channel is not None:
            return self.channel.name
        return self.conversation.title if self.conversation is not None else ""

    @property
    def role(self) -> str:
        if isinstance(self.member, ChannelMember):
            return self.member.role
        return MemberRole.MEMBER

    @property
    def is_manager(self) -> bool:
        return self.role in (MemberRole.OWNER, MemberRole.ADMIN)

    def filter(self) -> Q:
        if self.channel is not None:
            return Q(channel_id=self.channel.pk)
        return Q(conversation_id=self.conversation.pk if self.conversation is not None else 0)


# --- rooms and membership -------------------------------------------------------------------------


def channel_member(person: Person, channel_id: int) -> ChannelMember | None:
    return ChannelMember.objects.filter(channel_id=channel_id, person=person, left_at__isnull=True).first()


def conversation_member(person: Person, conversation_id: int) -> ConversationMember | None:
    return ConversationMember.objects.filter(
        conversation_id=conversation_id, person=person, left_at__isnull=True
    ).first()


def get_room(person: Person, key: str) -> Room:
    """The room if the person may read it; otherwise ChatError (same answer for "missing" and "forbidden")."""
    match = _ROOM.match(key or "")
    if not match:
        raise ChatError(NOT_FOUND)
    kind, pk = match.group(1), int(match.group(2))
    if kind == "c":
        channel = Channel.objects.select_related("space").filter(pk=pk).first()
        member = channel_member(person, pk) if channel else None
        if channel is None or member is None:
            raise ChatError(NOT_FOUND)
        return Room(key, channel=channel, member=member)
    conversation = Conversation.objects.filter(pk=pk).first()
    cmember = conversation_member(person, pk) if conversation else None
    if conversation is None or cmember is None:
        raise ChatError(NOT_FOUND)
    return Room(key, conversation=conversation, member=cmember)


def can_post(room: Room) -> bool:
    if room.channel is None:
        return True
    if room.channel.archived_at is not None or room.role == MemberRole.READ_ONLY:
        return False
    if room.channel.kind == ChannelKind.ANNOUNCE_ONLY:
        return room.is_manager
    return True


def member_rows(channel_id: int | None, conversation_id: int | None) -> QuerySet[Any]:
    """Current membership rows of a channel or a conversation."""
    if channel_id:
        return ChannelMember.objects.filter(channel_id=channel_id, left_at__isnull=True)
    return ConversationMember.objects.filter(conversation_id=conversation_id or 0, left_at__isnull=True)


def _room_ids(room: Room) -> tuple[int | None, int | None]:
    return (
        room.channel.pk if room.channel is not None else None,
        room.conversation.pk if room.conversation is not None else None,
    )


def room_member_ids(room: Room) -> list[int]:
    return list(member_rows(*_room_ids(room)).values_list("person_id", flat=True))


def can_create_space(person: Person) -> bool:
    # Map 9.1: "supervisor level and above" create a space and channels for their subtree.
    return can(person, "space.create") or can(person, "channel.create")


def create_space(actor: Person, name: str, unit_id: int | None = None) -> Space:
    if not can_create_space(actor):
        raise ChatError("ساخت فضا فقط برای سرپرست و بالاتر است.")
    name = (name or "").strip()[:120]
    if not name:
        raise ChatError("نام فضا را بنویسید.")
    with transaction.atomic():
        space = Space.objects.create(owner=actor, name=name, unit_id=unit_id)
        log_event("chat.space.created", actor=actor, obj=space, after={"name": name})
    return space


def create_channel(
    actor: Person,
    space: Space | None,
    name: str,
    *,
    kind: str = ChannelKind.TEXT,
    description: str = "",
    system: bool = False,
) -> Channel:
    """`system=True` is for channels created by other services (shared task); they check access."""
    if not system:
        if not can(actor, "channel.create"):
            raise ChatError("ساخت کانال فقط برای سرپرست و بالاتر است.")
        if space is not None and space.owner_id != actor.pk:
            raise ChatError("فقط مالک فضا در آن کانال می‌سازد.")
        if kind not in (ChannelKind.TEXT, ChannelKind.ANNOUNCE_ONLY):
            raise ChatError("نوع کانال مجاز نیست.")
    name = (name or "").strip()[:120]
    if not name:
        raise ChatError("نام کانال را بنویسید.")
    with transaction.atomic():
        channel = Channel.objects.create(
            space=space, name=name, kind=kind, description=description[:300], owner=actor
        )
        ChannelMember.objects.create(channel=channel, person=actor, role=MemberRole.OWNER)
        log_event("chat.channel.created", actor=actor, obj=channel, after={"name": name, "kind": kind})
    return channel


def add_channel_member(
    actor: Person, channel: Channel, person: Person, role: str = MemberRole.MEMBER
) -> None:
    room = get_room(actor, f"c{channel.pk}")
    if not room.is_manager:
        raise ChatError("فقط مالک یا مدیر کانال عضو اضافه می‌کند.")
    if role not in (MemberRole.ADMIN, MemberRole.MEMBER, MemberRole.READ_ONLY):
        raise ChatError("نقش مجاز نیست.")
    if role == MemberRole.ADMIN and room.role != MemberRole.OWNER:
        raise ChatError("فقط مالک کانال مدیر تعیین می‌کند.")
    _put_member(actor, channel, person, role)


def _put_member(actor: Person, channel: Channel, person: Person, role: str) -> None:
    with transaction.atomic():
        row = ChannelMember.objects.filter(channel=channel, person=person).first()
        before = {"role": row.role, "left": row.left_at is not None} if row else None
        if row is None:
            ChannelMember.objects.create(channel=channel, person=person, role=role)
        elif row.role == MemberRole.OWNER:
            return
        else:
            row.role, row.left_at = role, None
            row.save(update_fields=["role", "left_at", "updated_at"])
        log_event(
            "chat.member.added",
            actor=actor,
            obj=channel,
            before=before,
            after={"person_id": person.pk, "role": role},
        )


def open_dm(actor: Person, other: Person) -> Conversation:
    if other.pk == actor.pk or not other.is_active:
        raise ChatError("این همکار را نمی‌شود انتخاب کرد.")
    low, high = sorted((actor.pk, other.pk))
    key = f"{low}:{high}"
    existing = Conversation.objects.filter(dm_key=key).first()
    if existing is not None:
        return existing
    from core.rls import system_context

    try:
        with transaction.atomic(), system_context():
            conv = Conversation.objects.create(kind=ConversationKind.DM, created_by=actor, dm_key=key)
            for pid in (low, high):
                ConversationMember.objects.create(conversation=conv, person_id=pid)
            log_event("chat.conversation.created", actor=actor, obj=conv, after={"kind": "dm"})
    except IntegrityError:  # both opened it at the same moment
        with system_context():
            return Conversation.objects.get(dm_key=key)
    return conv


def create_group(actor: Person, title: str, people: list[Person]) -> Conversation:
    ids = sorted({p.pk for p in people if p.is_active} | {actor.pk})
    if len(ids) < 3:
        raise ChatError("برای گروه دست‌کم دو همکار انتخاب کنید.")
    if len(ids) > MAX_GROUP:
        raise ChatError("گروه کوچک حداکثر ۱۲ نفر است؛ برای بیشتر، کانال بسازید.")
    title = (title or "").strip()[:120] or "گروه"
    with transaction.atomic():
        conv = Conversation.objects.create(kind=ConversationKind.GROUP, title=title, created_by=actor)
        # the creator first: the RLS read policy of the next rows needs the creator to be a member
        for pid in [actor.pk, *[i for i in ids if i != actor.pk]]:
            ConversationMember.objects.create(conversation=conv, person_id=pid)
        log_event(
            "chat.conversation.created", actor=actor, obj=conv, after={"kind": "group", "size": len(ids)}
        )
    return conv


# --- messages -------------------------------------------------------------------------------------


def _clean_body(body: str) -> str:
    body = (body or "").replace("\r\n", "\n").strip()
    if not body:
        raise ChatError("پیام خالی است.")
    if len(body) > MAX_BODY:
        raise ChatError("پیام خیلی بلند است.")
    return body


def send(
    person: Person,
    room_key: str,
    body: str,
    client_uuid: uuid.UUID | str,
    *,
    parent_id: int | None = None,
    mentions: list[int] | None = None,
    urgent: bool = False,
    kind: str = MessageKind.TEXT,
) -> tuple[Message, bool]:
    """Store one message. A resend with the same client_uuid returns the first message (created=False)."""
    cu = uuid.UUID(str(client_uuid))
    old = Message.objects.filter(client_uuid=cu).first()
    if old is not None:
        if old.sender_id != person.pk:
            raise ChatError("شناسه پیام تکراری است.")
        return old, False
    room = get_room(person, room_key)
    if not can_post(room):
        raise ChatError("در این گفتگو اجازه ارسال ندارید.")
    text = _clean_body(body) if kind == MessageKind.TEXT else (body or "").strip()[:MAX_BODY]
    parent = None
    if parent_id:
        parent = Message.objects.filter(room.filter(), pk=parent_id, deleted_at__isnull=True).first()
        if parent is None:
            raise ChatError("پیامی که به آن پاسخ می‌دهید پیدا نشد.")
        if parent.parent_id:  # threads are one level deep, like the design
            parent = Message.objects.get(pk=parent.parent_id)
    members = set(room_member_ids(room))
    try:
        with transaction.atomic():
            msg = Message.objects.create(
                channel=room.channel,
                conversation=room.conversation,
                sender=person,
                parent=parent,
                body=text,
                search_text=normalize_fa(text),
                kind=kind,
                urgent=bool(urgent),
                client_uuid=cu,
            )
            mentioned = sorted(
                {int(m) for m in (mentions or []) if int(m) in members and int(m) != person.pk}
            )
            Mention.objects.bulk_create([Mention(message=msg, person_id=pid) for pid in mentioned])
            log_event(
                "chat.message.sent",
                actor=person,
                obj=msg,
                after={"room": room.key, "kind": kind, "parent": parent.pk if parent else None},
            )
            _mark_read(room, msg.pk)
            _notify_new(person, room, msg, members, set(mentioned))
    except IntegrityError:
        # the same client_uuid was stored a moment ago by a parallel connection
        return Message.objects.get(client_uuid=cu), False
    return msg, True


def _quiet_for(person_id: int, room: Room, now: datetime) -> bool:
    """Muted room or «مزاحم نشوید» (urgent messages still notify)."""
    until = (
        member_rows(*_room_ids(room))
        .filter(person_id=person_id)
        .values_list("muted_until", flat=True)
        .first()
    )
    if until is not None and until > now:
        return True
    dnd = ChatPreference.objects.filter(person_id=person_id).values_list("dnd_until", flat=True).first()
    return dnd is not None and dnd > now


def _notify_new(sender: Person, room: Room, msg: Message, members: set[int], mentioned: set[int]) -> None:
    """Notifications never carry the text (catalogue titles only). Channels notify only on @mention;
    direct and group chats notify every member. Outside shift the delivery layer keeps it in-app."""
    now = timezone.now()
    targets = members - {sender.pk} if room.conversation is not None else mentioned
    for pid in sorted(targets):
        if not msg.urgent and _quiet_for(pid, room, now):
            continue
        kind = "chat.mention" if pid in mentioned else "chat.direct"
        notify(
            pid,
            kind,
            ref_type="chat.room",
            ref_id=room.key,
            level="urgent" if msg.urgent else None,
        )


def _own_message(person: Person, message_id: int) -> Message:
    msg = Message.objects.filter(pk=message_id).first()
    if msg is None:
        raise ChatError("پیام پیدا نشد.")
    get_room(person, msg.room)  # still a member
    if msg.sender_id != person.pk:
        raise ChatError("فقط پیام خودتان را می‌توانید تغییر دهید.")
    if msg.deleted_at is not None:
        raise ChatError("این پیام حذف شده است.")
    return msg


def edit(person: Person, message_id: int, body: str) -> Message:
    text = _clean_body(body)
    with transaction.atomic():
        msg = _own_message(person, message_id)
        if msg.body == text:
            return msg
        MessageVersion.objects.create(message=msg, body=msg.body, reason="edit", by=person)
        msg.body, msg.search_text, msg.edited_at = text, normalize_fa(text), timezone.now()
        msg.save(update_fields=["body", "search_text", "edited_at"])
        log_event("chat.message.edited", actor=person, obj=msg, after={"room": msg.room})
    return msg


def delete(person: Person, message_id: int) -> Message:
    """Soft delete: the text moves to message_versions; members see «این پیام حذف شد»."""
    with transaction.atomic():
        msg = _own_message(person, message_id)
        MessageVersion.objects.create(message=msg, body=msg.body, reason="delete", by=person)
        msg.body, msg.search_text, msg.deleted_at = "", "", timezone.now()
        msg.save(update_fields=["body", "search_text", "deleted_at"])
        log_event("chat.message.deleted", actor=person, obj=msg, after={"room": msg.room})
    return msg


def _readable(person: Person, message_id: int) -> tuple[Message, Room]:
    msg = Message.objects.filter(pk=message_id, deleted_at__isnull=True).first()
    if msg is None:
        raise ChatError("پیام پیدا نشد.")
    return msg, get_room(person, msg.room)


def react(person: Person, message_id: int, emoji: str) -> bool:
    """Toggle a reaction. Returns True when the reaction is now on."""
    if emoji not in EMOJIS:
        raise ChatError("این واکنش مجاز نیست.")
    msg, room = _readable(person, message_id)
    del room  # read-only members may still react (map 9.2: "only reactions")
    with transaction.atomic():
        row = MessageReaction.objects.filter(message=msg, person=person, emoji=emoji).first()
        if row is None:
            MessageReaction.objects.create(message=msg, person=person, emoji=emoji)
            on = True
        else:
            row.removed_at = None if row.removed_at else timezone.now()
            row.save(update_fields=["removed_at"])
            on = row.removed_at is None
        log_event("chat.message.reacted", actor=person, obj=msg, after={"emoji": emoji, "on": on})
    return on


def pin(person: Person, message_id: int, on: bool = True) -> None:
    msg, room = _readable(person, message_id)
    if room.channel is not None and not room.is_manager:
        raise ChatError("فقط مالک یا مدیر کانال پیام سنجاق می‌کند.")
    with transaction.atomic():
        row = MessagePin.objects.filter(message=msg).first()
        if on:
            if row is None:
                MessagePin.objects.create(message=msg, pinned_by=person)
            elif row.unpinned_at is not None:
                row.unpinned_at, row.pinned_by = None, person
                row.save(update_fields=["unpinned_at", "pinned_by"])
        elif row is not None and row.unpinned_at is None:
            row.unpinned_at = timezone.now()
            row.save(update_fields=["unpinned_at"])
        log_event("chat.message.pinned", actor=person, obj=msg, after={"on": on})


def _mark_read(room: Room, message_id: int) -> None:
    member = room.member
    if member is None or (member.last_read_message_id or 0) >= message_id:
        return
    type(member).objects.filter(pk=member.pk).update(last_read_message_id=message_id)
    member.last_read_message_id = message_id


def mark_read(person: Person, room_key: str, message_id: int | None = None) -> int:
    room = get_room(person, room_key)
    last = (
        message_id
        or Message.objects.filter(room.filter()).order_by("-id").values_list("id", flat=True).first()
    )
    if last:
        _mark_read(room, int(last))
    return int(last or 0)


def set_mute(person: Person, room_key: str, until: datetime | None) -> None:
    room = get_room(person, room_key)
    if room.member is None:
        raise ChatError(NOT_FOUND)
    type(room.member).objects.filter(pk=room.member.pk).update(muted_until=until)


def set_dnd(person: Person, until: datetime | None) -> None:
    with transaction.atomic():
        ChatPreference.objects.update_or_create(person=person, defaults={"dnd_until": until})
        log_event("chat.dnd.changed", actor=person, obj=person, after={"until": until})


def dnd_until(person: Person) -> datetime | None:
    until = ChatPreference.objects.filter(person=person).values_list("dnd_until", flat=True).first()
    return until if until and until > timezone.now() else None


# --- reading --------------------------------------------------------------------------------------


def my_room_filter(person: Person) -> Q:
    channels = ChannelMember.objects.filter(person=person, left_at__isnull=True).values("channel_id")
    convs = ConversationMember.objects.filter(person=person, left_at__isnull=True).values("conversation_id")
    return Q(channel_id__in=channels) | Q(conversation_id__in=convs)


def history(person: Person, room: Room, *, before_id: int | None = None, limit: int = 50) -> list[Message]:
    qs = Message.objects.filter(room.filter(), parent__isnull=True)
    if before_id:
        qs = qs.filter(id__lt=before_id)
    rows = list(qs.select_related("sender").order_by("-id")[:limit])
    rows.reverse()
    return rows


def thread(person: Person, message_id: int) -> tuple[Message, list[Message]]:
    root, room = _readable(person, message_id)
    replies = Message.objects.filter(room.filter(), parent=root).select_related("sender").order_by("id")
    return root, list(replies)


def since(person: Person, last_id: int, limit: int = 500) -> list[Message]:
    """Missed-message recovery after a reconnect: everything newer than the last id the client saw."""
    return list(
        Message.objects.filter(my_room_filter(person), id__gt=last_id)
        .select_related("sender")
        .order_by("id")[:limit]
    )


def search(person: Person, query: str, room: Room | None = None, limit: int = 50) -> QuerySet[Message]:
    key = normalize_fa(query)
    if len(key) < 2:
        return Message.objects.none()
    qs = Message.objects.filter(my_room_filter(person), deleted_at__isnull=True, search_text__contains=key)
    if room is not None:
        qs = qs.filter(room.filter())
    return qs.select_related("sender").order_by("-id")[:limit]


def unread_by_room(person: Person) -> dict[str, int]:
    out: dict[str, int] = {}
    for model, field, prefix in (
        (ChannelMember, "channel_id", "c"),
        (ConversationMember, "conversation_id", "v"),
    ):
        rows: QuerySet[Any] = model.objects.filter(person=person, left_at__isnull=True)
        for row in rows:
            rid = getattr(row, field)
            n = (
                Message.objects.filter(
                    **{field: rid}, id__gt=row.last_read_message_id or 0, deleted_at__isnull=True
                )
                .exclude(sender=person)
                .count()
            )
            out[f"{prefix}{rid}"] = n
    return out


def sidebar(person: Person) -> dict[str, Any]:
    """Spaces, channels, shared-task channels and direct chats of the person (the left column)."""
    unread = unread_by_room(person)
    memberships = (
        ChannelMember.objects.filter(person=person, left_at__isnull=True)
        .select_related("channel", "channel__space", "channel__owner")
        .order_by("channel__name")
    )
    spaces: dict[int, dict[str, Any]] = {}
    loose: list[dict[str, Any]] = []
    collab: list[dict[str, Any]] = []
    for m in memberships:
        ch = m.channel
        item = {
            "key": f"c{ch.pk}",
            "name": ch.name,
            "channel": ch,
            "role": m.role,
            "unread": unread.get(f"c{ch.pk}", 0),
        }
        if ch.kind == ChannelKind.COLLAB:
            collab.append(item)
        elif ch.space is not None:
            box = spaces.setdefault(ch.space.pk, {"space": ch.space, "channels": [], "unread": 0})
            box["channels"].append(item)
            box["unread"] += item["unread"]
        else:
            loose.append(item)
    for space in Space.objects.filter(owner=person, deleted_at__isnull=True):
        spaces.setdefault(space.pk, {"space": space, "channels": [], "unread": 0})
    direct = []
    convs = (
        ConversationMember.objects.filter(person=person, left_at__isnull=True)
        .select_related("conversation")
        .order_by("-conversation__updated_at")
    )
    for cm in convs:
        conv = cm.conversation
        title = conv.title
        other = None
        if conv.kind == ConversationKind.DM:
            other = Person.objects.filter(
                pk__in=ConversationMember.objects.filter(conversation=conv)
                .exclude(person=person)
                .values("person_id")
            ).first()
            title = other.full_name if other else "گفتگو"
        direct.append(
            {"key": f"v{conv.pk}", "name": title, "other": other, "unread": unread.get(f"v{conv.pk}", 0)}
        )
    return {
        "spaces": list(spaces.values()),
        "loose": loose,
        "collab": collab,
        "direct": direct,
        "unread": unread,
    }


def members_panel(room: Room) -> dict[str, list[Any]]:
    if room.channel is None:
        people = Person.objects.filter(pk__in=room_member_ids(room)).order_by("last_name")
        return {"owner": [], "admins": [], "members": list(people), "read_only": []}
    rows = (
        ChannelMember.objects.filter(channel=room.channel, left_at__isnull=True)
        .select_related("person")
        .order_by("person__last_name")
    )
    groups: dict[str, list[Any]] = {"owner": [], "admins": [], "members": [], "read_only": []}
    key = {"owner": "owner", "admin": "admins", "member": "members", "read_only": "read_only"}
    for r in rows:
        groups[key[r.role]].append(r.person)
    return groups


def reactions_of(message_ids: list[int]) -> dict[int, list[tuple[str, int]]]:
    out: dict[int, list[tuple[str, int]]] = {}
    rows = (
        MessageReaction.objects.filter(message_id__in=message_ids, removed_at__isnull=True)
        .values("message_id", "emoji")
        .annotate(n=Count("id"))
        .order_by("message_id", "emoji")
    )
    for r in rows:
        out.setdefault(r["message_id"], []).append((r["emoji"], r["n"]))
    return out


def reply_stats(message_ids: list[int]) -> dict[int, tuple[int, datetime]]:
    out: dict[int, tuple[int, datetime]] = {}
    for m in Message.objects.filter(parent_id__in=message_ids, deleted_at__isnull=True).values(
        "parent_id", "created_at"
    ):
        n, last = out.get(m["parent_id"], (0, m["created_at"]))
        out[m["parent_id"]] = (n + 1, max(last, m["created_at"]))
    return out


def read_by(message: Message) -> list[Person]:
    """«خوانده شد»: members whose read pointer passed this message (sender excluded)."""
    ids = (
        member_rows(message.channel_id, message.conversation_id)
        .filter(last_read_message_id__gte=message.pk)
        .values("person_id")
    )
    return list(Person.objects.filter(pk__in=ids).exclude(pk=message.sender_id))


def as_payload(msg: Message) -> dict[str, Any]:
    """What the WebSocket sends for one message (only to members of its room)."""
    sender = msg.sender
    return {
        "id": msg.pk,
        "room": msg.room,
        "sender": {"id": sender.pk, "name": sender.full_name, "initials": sender.initials},
        "parent": msg.parent_id,
        "kind": msg.kind,
        "urgent": msg.urgent,
        "body": "" if msg.deleted_at else msg.body,
        "deleted": msg.deleted_at is not None,
        "edited": msg.edited_at is not None,
        "client_uuid": str(msg.client_uuid),
        "at": msg.created_at.isoformat(),
    }


def audience(msg: Message) -> list[int]:
    """Who receives a message live: the members of its room."""
    return sorted(set(member_rows(msg.channel_id, msg.conversation_id).values_list("person_id", flat=True)))


def pinned(room: Room) -> list[Message]:
    ids = MessagePin.objects.filter(unpinned_at__isnull=True, message__deleted_at__isnull=True).values(
        "message_id"
    )
    return list(
        Message.objects.filter(room.filter(), pk__in=ids).select_related("sender").order_by("-id")[:5]
    )
