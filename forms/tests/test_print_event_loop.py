"""Printing must work on Windows even though Daphne forces the Selector event-loop policy."""

from __future__ import annotations

import asyncio
import sys

import pytest

from forms import printing


class _Proactorish(asyncio.DefaultEventLoopPolicy):
    pass


class _Selectorish(asyncio.DefaultEventLoopPolicy):
    pass


def test_windows_swaps_the_loop_policy_only_while_printing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(asyncio, "WindowsProactorEventLoopPolicy", _Proactorish, raising=False)
    old = asyncio.get_event_loop_policy()
    selector = _Selectorish()
    asyncio.set_event_loop_policy(selector)
    try:
        with printing._subprocess_capable_loop():
            assert isinstance(asyncio.get_event_loop_policy(), _Proactorish)
        assert asyncio.get_event_loop_policy() is selector
    finally:
        asyncio.set_event_loop_policy(old)


def test_other_platforms_keep_their_policy() -> None:
    before = asyncio.get_event_loop_policy()
    with printing._subprocess_capable_loop():
        assert asyncio.get_event_loop_policy() is before
