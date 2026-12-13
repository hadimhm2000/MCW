"""Offline queue, server side (AGENTS.md rule 8; map_04 offline section).

A device sends `{client_uuid, kind, payload, client_at}`. The first time, the registered handler runs
and its answer is stored with the uuid; every resend of the same uuid returns that stored answer and
changes nothing. Answers:

- applied:  the action was done (or was already in that state: out-of-order delivery is harmless);
- conflict: the world changed while the device was offline (e.g. the task went to someone else);
- rejected: the action is not allowed or the data is invalid.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction

from core.models import ClientOperation
from identity.models import Person


@dataclass
class OpResult:
    status: str  # applied / conflict / rejected
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "message": self.message, **self.data}


class Conflict(Exception):  # noqa: N818 - control flow, not an error of ours
    pass


class Rejected(Exception):  # noqa: N818
    pass


Handler = Callable[[Person, dict[str, Any], uuid.UUID], OpResult]
HANDLERS: dict[str, Handler] = {}


def register(kind: str, handler: Handler) -> None:
    HANDLERS[kind] = handler


def apply(
    person: Person,
    client_uuid: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    client_at: datetime | None = None,
) -> tuple[OpResult, bool]:
    """Run the operation once. Returns (result, duplicate)."""
    old = ClientOperation.objects.filter(client_uuid=client_uuid).first()
    if old is not None:
        return _stored(old, person), True
    handler = HANDLERS.get(kind)
    if handler is None:
        return OpResult("rejected", "نوع عملیات ناشناخته است."), False
    try:
        with transaction.atomic():
            op = ClientOperation.objects.create(
                client_uuid=client_uuid, person=person, kind=kind, status="pending", client_at=client_at
            )
            try:
                with transaction.atomic():
                    result = handler(person, payload, client_uuid)
            except Conflict as exc:
                result = OpResult("conflict", str(exc))
            except Rejected as exc:
                result = OpResult("rejected", str(exc))
            op.status, op.result = result.status, result.as_dict()
            op.save(update_fields=["status", "result"])
    except IntegrityError:  # the same uuid arrived twice at the same moment, or is someone else's
        old = ClientOperation.objects.filter(client_uuid=client_uuid).first()
        if old is None:  # RLS hides another person's operation
            return OpResult("rejected", "این شناسه متعلق به شخص دیگری است."), True
        return _stored(old, person), True
    return result, False


def _stored(op: ClientOperation, person: Person) -> OpResult:
    if op.person_id != person.pk:
        return OpResult("rejected", "این شناسه متعلق به شخص دیگری است.")
    data = dict(op.result)
    return OpResult(str(data.pop("status", op.status)), str(data.pop("message", "")), data)
