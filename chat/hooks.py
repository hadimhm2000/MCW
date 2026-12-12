"""Connection points: the dashboard «پیام‌های شخصی من» feed and the offline «send message» action."""

from __future__ import annotations

import uuid
from typing import Any

from django.db import transaction

from chat import services
from core import feeds, offline
from identity.models import Person
from org.access import can


def messages_feed(person: Person) -> feeds.Feed:
    side = services.sidebar(person)
    items: list[feeds.FeedItem] = []
    for d in side["direct"]:
        if d["unread"]:
            items.append(
                feeds.FeedItem(
                    title=d["name"], subtitle="پیام مستقیم", url=f"/chat/{d['key']}/", unread=d["unread"]
                )
            )
    for box in side["spaces"]:
        for ch in box["channels"]:
            if ch["unread"]:
                items.append(
                    feeds.FeedItem(
                        title=f"# {ch['name']}",
                        subtitle=box["space"].name,
                        url=f"/chat/{ch['key']}/",
                        unread=ch["unread"],
                    )
                )
    for ch in side["collab"] + side["loose"]:
        if ch["unread"]:
            items.append(
                feeds.FeedItem(
                    title=ch["name"], subtitle="کار مشترک", url=f"/chat/{ch['key']}/", unread=ch["unread"]
                )
            )
    items.sort(key=lambda i: -i.unread)
    return feeds.Feed(items=items[:5], unread=sum(i.unread for i in items), available=True)


def announcements_feed(person: Person) -> feeds.Feed:
    from django.utils.timesince import timesince

    from chat import announcements
    from chat.services import directory

    rows = announcements.unread_for(person)
    authors = directory(a.author_id for a in rows)
    items = []
    for a in rows[:3]:
        who = authors.get(a.author_id)
        items.append(
            feeds.FeedItem(
                title=a.title,
                subtitle=f"از {who.full_name if who else ''} · {timesince(a.published_at)} پیش",
                url=f"/announcements/{a.pk}/",
                extra={"id": a.pk, "level": a.level, "ack": a.requires_read_ack},
            )
        )
    return feeds.Feed(items=items, unread=len(rows), available=True)


def offline_send(person: Person, payload: dict[str, Any], client_uuid: uuid.UUID) -> offline.OpResult:
    if not can(person, "message.send"):
        raise offline.Rejected("اجازه این کار را ندارید.")
    parent = str(payload.get("parent", ""))
    try:
        msg, created = services.send(
            person,
            str(payload.get("room", "")),
            str(payload.get("body", "")),
            client_uuid,
            parent_id=int(parent) if parent.isdigit() else None,
        )
    except services.ChatError as exc:
        raise offline.Rejected(str(exc)) from exc
    if created:
        from chat.consumers import broadcast

        transaction.on_commit(lambda: broadcast(msg.pk))
    return offline.OpResult("applied", "ارسال شد", {"id": msg.pk})


def register_all() -> None:
    from identity.invites import register_on_use
    from identity.models import InvitePurpose

    feeds.register("messages", messages_feed)
    feeds.register("announcements", announcements_feed)
    register_on_use(InvitePurpose.JOIN_CHANNEL, services.join_from_invite)
    offline.register("chat_send", offline_send)
