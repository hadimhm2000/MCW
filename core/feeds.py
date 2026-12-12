"""Dashboard feeds that later phases fill in (messages, announcements, letters).

Phase 3 registers real providers with `register("messages", fn)`. Until then every feed is empty,
so the dashboard shows its empty states. A provider receives the person and returns a `Feed`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

FEEDS = ("messages", "announcements", "letters")


@dataclass
class FeedItem:
    title: str
    subtitle: str = ""
    url: str = ""
    unread: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Feed:
    items: list[FeedItem] = field(default_factory=list)
    unread: int = 0
    available: bool = False  # False = the feature is not built yet


Provider = Callable[[Any], Feed]
_providers: dict[str, Provider] = {}


def register(name: str, provider: Provider) -> None:
    if name not in FEEDS:
        raise ValueError(f"Unknown feed: {name}")
    _providers[name] = provider


def unregister(name: str) -> None:
    _providers.pop(name, None)


def get(name: str, person: Any) -> Feed:
    provider = _providers.get(name)
    return provider(person) if provider else Feed()
