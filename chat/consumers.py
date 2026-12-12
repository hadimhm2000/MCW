"""Real-time messenger socket (`/ws/chat/`).

Every logged-in socket joins one personal group (`chat.p.<person id>`); a new message is pushed to the
personal group of each member of its room, so membership changes need no group bookkeeping.

Client -> server (JSON):
  {"type": "sync", "since": <last message id seen>}         missed-message recovery after reconnect
  {"type": "send", "room": "c12", "body": "...", "client_uuid": "...", "parent": 5, "mentions": [3]}
  {"type": "read", "room": "c12", "message_id": 40}
Server -> client: {"type": "message", "message": {...}}, {"type": "ack", "client_uuid", "id"},
  {"type": "sync", "messages": [...]}, {"type": "error", "client_uuid", "message"}.
Every database call runs in a transaction with the person's RLS context.
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.layers import get_channel_layer

from chat import services
from core.rls import rls_context
from identity.models import Person


def person_group(person_id: int) -> str:
    return f"chat.p.{person_id}"


def broadcast(message_id: int) -> None:
    """Push a stored message to every member of its room (call after the transaction commits)."""
    from chat.models import Message

    layer = get_channel_layer()
    if layer is None:
        return
    with rls_context(None, system=True):
        msg = Message.objects.select_related("sender").get(pk=message_id)
        payload = services.as_payload(msg)
        members = services.audience(msg)
    for pid in members:
        async_to_sync(layer.group_send)(person_group(pid), {"type": "chat.message", "message": payload})


class ChatConsumer(AsyncJsonWebsocketConsumer):  # type: ignore[misc]
    person: Person | None = None

    async def connect(self) -> None:
        person = self.scope.get("person")
        if person is None:
            await self.close(code=4401)
            return
        self.person = person
        await self.channel_layer.group_add(person_group(person.pk), self.channel_name)
        await self.accept()

    async def disconnect(self, code: int) -> None:
        if self.person is not None:
            await self.channel_layer.group_discard(person_group(self.person.pk), self.channel_name)

    async def receive_json(self, content: Any, **kwargs: Any) -> None:
        if not isinstance(content, dict):
            return
        reply, to_broadcast = await database_sync_to_async(self.handle)(content)
        if reply is not None:
            await self.send_json(reply)
        if to_broadcast:
            for pid, payload in to_broadcast:
                await self.channel_layer.group_send(
                    person_group(pid), {"type": "chat.message", "message": payload}
                )

    async def chat_message(self, event: dict[str, Any]) -> None:
        await self.send_json({"type": "message", "message": event["message"]})

    # --- sync part (runs in a worker thread with its own RLS transaction) ---

    def handle(
        self, content: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[tuple[int, dict[str, Any]]]]:
        person = self.person
        if person is None:
            return None, []
        kind = content.get("type")
        cu = str(content.get("client_uuid", ""))
        try:
            with rls_context(person.pk):
                if kind == "sync":
                    since = int(content.get("since") or 0)
                    rows = services.since(person, since)
                    return {"type": "sync", "messages": [services.as_payload(m) for m in rows]}, []
                if kind == "send":
                    parent = content.get("parent")
                    msg, created = services.send(
                        person,
                        str(content.get("room", "")),
                        str(content.get("body", "")),
                        cu,
                        parent_id=int(parent) if parent else None,
                        mentions=[int(x) for x in content.get("mentions") or [] if str(x).isdigit()],
                        urgent=bool(content.get("urgent")),
                    )
                    out: list[tuple[int, dict[str, Any]]] = []
                    if created:
                        payload = services.as_payload(msg)
                        out = [(pid, payload) for pid in services.audience(msg)]
                    return {"type": "ack", "client_uuid": cu, "id": msg.pk, "duplicate": not created}, out
                if kind == "read":
                    last = services.mark_read(
                        person, str(content.get("room", "")), int(content.get("message_id") or 0) or None
                    )
                    return {"type": "read", "room": content.get("room"), "message_id": last}, []
        except services.ChatError as exc:
            return {"type": "error", "client_uuid": cu, "message": str(exc)}, []
        except (ValueError, TypeError):
            return {"type": "error", "client_uuid": cu, "message": "درخواست نامعتبر است."}, []
        return None, []
