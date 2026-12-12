"""WebSocket tests: session auth, reconnect recovery, duplicate send, 200 concurrent messages.

The communicators are driven with async_to_sync from the test thread, so the consumer's database calls
run on the test's own connection (inside its transaction) and need no transactional test case.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator

from chat.models import Message
from chat.routing import websocket_urlpatterns
from chat.ws_auth import SessionPersonMiddleware

pytestmark = pytest.mark.django_db

APP = SessionPersonMiddleware(URLRouter(websocket_urlpatterns))


@pytest.fixture(autouse=True)
def _keep_test_connection(monkeypatch: Any) -> None:
    import channels.db

    monkeypatch.setattr(channels.db, "close_old_connections", lambda: None)


def _comm(headers: list[tuple[bytes, bytes]] | None = None) -> WebsocketCommunicator:
    return WebsocketCommunicator(APP, "/ws/chat/", headers=headers or [])


async def _drain(comm: WebsocketCommunicator, until: int, kind: str) -> list[dict[str, Any]]:
    got: list[dict[str, Any]] = []
    while len(got) < until:
        data = await comm.receive_json_from(timeout=5)
        if data["type"] == kind:
            got.append(data)
    return got


def test_anonymous_socket_is_refused():
    async def run() -> bool:
        comm = _comm()
        connected, _ = await comm.connect()
        await comm.disconnect()
        return bool(connected)

    assert async_to_sync(run)() is False


def test_send_is_delivered_and_duplicate_is_ignored(chat, ws_headers):
    a_headers, b_headers = ws_headers(chat["worker"]), ws_headers(chat["worker2"])
    cu = str(uuid.uuid4())

    async def run() -> tuple[list[Any], list[Any], Any]:
        a, b = _comm(a_headers), _comm(b_headers)
        assert (await a.connect())[0] and (await b.connect())[0]
        msg = {"type": "send", "room": chat["room"], "body": "سلام", "client_uuid": cu}
        await a.send_json_to(msg)
        await a.send_json_to(msg)  # resend after a "dropped" ack
        acks = await _drain(a, 2, "ack")
        got = await _drain(b, 1, "message")
        nothing = await b.receive_nothing(timeout=0.2)
        await a.disconnect()
        await b.disconnect()
        return acks, got, nothing

    acks, got, nothing = async_to_sync(run)()
    assert acks[0]["id"] == acks[1]["id"] and acks[1]["duplicate"] is True
    assert got[0]["message"]["body"] == "سلام" and nothing is True
    assert Message.objects.filter(client_uuid=cu).count() == 1


def test_reconnect_recovers_missed_messages(chat, ws_headers):
    a_headers, b_headers = ws_headers(chat["worker"]), ws_headers(chat["worker2"])

    async def run() -> list[Any]:
        a, b = _comm(a_headers), _comm(b_headers)
        await a.connect()
        await b.connect()
        await a.send_json_to(
            {"type": "send", "room": chat["room"], "body": "قبل", "client_uuid": str(uuid.uuid4())}
        )
        seen = (await _drain(b, 1, "message"))[0]["message"]["id"]
        await b.disconnect()  # connection drops
        for i in range(3):
            await a.send_json_to(
                {
                    "type": "send",
                    "room": chat["room"],
                    "body": f"در غیاب {i}",
                    "client_uuid": str(uuid.uuid4()),
                }
            )
        await _drain(a, 4, "ack")
        b2 = _comm(b_headers)
        await b2.connect()
        await b2.send_json_to({"type": "sync", "since": seen})
        data = (await _drain(b2, 1, "sync"))[0]
        await a.disconnect()
        await b2.disconnect()
        return list(data["messages"])

    missed = async_to_sync(run)()
    assert [m["body"] for m in missed] == ["در غیاب 0", "در غیاب 1", "در غیاب 2"]


def test_non_member_socket_gets_nothing(chat, ws_headers):
    a_headers, x_headers = ws_headers(chat["worker"]), ws_headers(chat["worker_b"])

    async def run() -> tuple[bool, dict[str, Any], dict[str, Any]]:
        a, x = _comm(a_headers), _comm(x_headers)
        await a.connect()
        await x.connect()
        await a.send_json_to(
            {"type": "send", "room": chat["room"], "body": "داخلی", "client_uuid": str(uuid.uuid4())}
        )
        await _drain(a, 1, "ack")
        quiet = await x.receive_nothing(timeout=0.2)
        await x.send_json_to({"type": "sync", "since": 0})
        synced = await x.receive_json_from(timeout=5)
        await x.send_json_to(
            {"type": "send", "room": chat["room"], "body": "نفوذ", "client_uuid": str(uuid.uuid4())}
        )
        refused = await x.receive_json_from(timeout=5)
        await a.disconnect()
        await x.disconnect()
        return quiet, synced, refused

    quiet, synced, refused = async_to_sync(run)()
    assert quiet is True and synced["messages"] == [] and refused["type"] == "error"


def test_200_concurrent_messages(chat, ws_headers):
    senders = [chat["worker"], chat["worker2"], chat["sup"]]
    headers = [ws_headers(p) for p in senders]
    reader_headers = ws_headers(chat["worker"])

    async def run() -> tuple[int, list[int]]:
        comms = [_comm(h) for h in headers]
        reader = _comm(reader_headers)
        for c in [*comms, reader]:
            await c.connect()

        async def burst(c: WebsocketCommunicator, n: int, offset: int) -> None:
            for i in range(n):
                await c.send_json_to(
                    {
                        "type": "send",
                        "room": chat["room"],
                        "body": f"پیام {offset + i}",
                        "client_uuid": str(uuid.uuid4()),
                    }
                )

        await asyncio.gather(burst(comms[0], 67, 0), burst(comms[1], 67, 67), burst(comms[2], 66, 134))
        got = await _drain(reader, 200, "message")
        for c in [*comms, reader]:
            await c.disconnect()
        return len(got), [g["message"]["id"] for g in got]

    n, ids = async_to_sync(run)()
    assert n == 200 and len(set(ids)) == 200
    assert Message.objects.filter(channel=chat["channel"]).count() == 200
    bodies = set(Message.objects.filter(channel=chat["channel"]).values_list("body", flat=True))
    assert bodies == {f"پیام {i}" for i in range(200)}
