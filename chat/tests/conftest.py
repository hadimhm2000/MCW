"""Chat tests reuse the phase 2 `world` fixture and add a channel with members."""

from __future__ import annotations

from typing import Any

import pytest

from chat import services
from chat.models import Space
from work.tests.conftest import world  # noqa: F401


@pytest.fixture
def chat(world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    w = world
    space = Space.objects.create(owner=w["sup"], name="نگهداری")
    channel = services.create_channel(w["sup"], space, "هماهنگی شیفت")
    services.add_channel_member(w["sup"], channel, w["worker"])
    services.add_channel_member(w["sup"], channel, w["worker2"])
    return {**w, "space": space, "channel": channel, "room": f"c{channel.pk}"}


@pytest.fixture
def ws_headers() -> Any:
    from identity.models import LoginSession
    from identity.sessions import SESSION_COOKIE, hash_key, new_session_key

    def _headers(person: Any) -> list[tuple[bytes, bytes]]:
        key = new_session_key()
        LoginSession.objects.create(person=person, key_hash=hash_key(key))
        return [(b"cookie", f"{SESSION_COOKIE}={key}".encode()), (b"origin", b"http://testserver")]

    return _headers
