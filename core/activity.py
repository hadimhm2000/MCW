"""Append-only activity log with a SHA-256 hash chain (section 12, AGENTS.md rule 3).

`log_event` must be called inside the caller's transaction, so the business change and
its audit row commit (or roll back) together.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.utils import timezone

from core.models import ActivityEvent

if TYPE_CHECKING:
    from identity.models import Person
    from org.models import Unit

# Any constant works; it only has to be the same for every writer of activity_events.
_CHAIN_LOCK_KEY = 7_340_001


def canonical_json(data: Any) -> str:
    """Stable JSON: sorted keys, no spaces, UTF-8 kept, Decimal/datetime via DjangoJSONEncoder."""
    return json.dumps(data, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize(value: Any) -> Any:
    """Round-trip through JSON so that the hashed form equals what jsonb gives back."""
    if value is None:
        return None
    return json.loads(canonical_json(value))


def compute_hash(
    *,
    prev_hash: str,
    actor_id: int | None,
    action: str,
    object_type: str,
    object_id: str,
    unit_id: int | None,
    before: Any,
    after: Any,
    device: str,
    ip: str | None,
    at: datetime,
) -> str:
    payload = {
        "prev_hash": prev_hash,
        "actor_id": actor_id,
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "unit_id": unit_id,
        "before": _normalize(before),
        "after": _normalize(after),
        "device": device,
        "ip": ip,
        "at": at.astimezone(UTC).isoformat(timespec="microseconds"),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def log_event(
    action: str,
    *,
    actor: Person | None = None,
    obj: Any = None,
    object_type: str = "",
    object_id: str | int = "",
    unit: Unit | None = None,
    before: Any = None,
    after: Any = None,
    device: str = "",
    ip: str | None = None,
) -> ActivityEvent:
    """Append one event to the chain. Requires an open transaction (atomic block)."""
    if not connection.in_atomic_block:
        raise RuntimeError("log_event must run inside the caller's transaction (transaction.atomic).")
    if obj is not None:
        object_type = object_type or obj._meta.label_lower
        object_id = object_id or obj.pk
    with connection.cursor() as cursor:
        # Serialize writers so that prev_hash is always the latest hash.
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_CHAIN_LOCK_KEY])
    last = ActivityEvent.objects.order_by("-id").values_list("hash", flat=True).first()
    prev_hash = last or ""
    at = timezone.now()
    before_n, after_n = _normalize(before), _normalize(after)
    fields = {
        "actor_id": actor.pk if actor else None,
        "action": action,
        "object_type": object_type,
        "object_id": str(object_id),
        "unit_id": unit.pk if unit else None,
        "before": before_n,
        "after": after_n,
        "device": device[:200],
        "ip": ip,
        "at": at,
    }
    event_hash = compute_hash(prev_hash=prev_hash, **fields)
    return ActivityEvent.objects.create(prev_hash=prev_hash, hash=event_hash, **fields)


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    checked: int
    broken_at: int | None = None
    reason: str = ""


def verify_chain(batch_size: int = 1000) -> ChainReport:
    """Recompute every hash in id order. Returns where the chain first breaks, if it does."""
    prev_hash = ""
    checked = 0
    qs = ActivityEvent.objects.order_by("id")
    for event in qs.iterator(chunk_size=batch_size):
        if event.prev_hash != prev_hash:
            return ChainReport(False, checked, event.pk, "prev_hash does not match the previous event")
        expected = compute_hash(
            prev_hash=event.prev_hash,
            actor_id=event.actor_id,
            action=event.action,
            object_type=event.object_type,
            object_id=event.object_id,
            unit_id=event.unit_id,
            before=event.before,
            after=event.after,
            device=event.device,
            ip=event.ip,
            at=event.at,
        )
        if expected != event.hash:
            return ChainReport(False, checked, event.pk, "hash does not match the event content")
        prev_hash = event.hash
        checked += 1
    return ChainReport(True, checked)


def snapshot(obj: Any, fields: list[str]) -> dict[str, Any]:
    """Small helper to build before/after dicts from model fields."""
    return {f: getattr(obj, f) for f in fields}


__all__ = ["ChainReport", "canonical_json", "log_event", "snapshot", "verify_chain"]
