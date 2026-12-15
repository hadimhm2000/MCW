"""One-time invite links and QR codes (section 4.4).

- random 256-bit token; only its SHA-256 hash is stored;
- single use through an atomic conditional UPDATE (two people racing: exactly one wins);
- expires after `invite.ttl_hours` (max 24), revocable by its creator;
- bound to one purpose and one target; using it needs a logged-in person
  (account activation proves the person with an SMS code to the phone on record);
- links with `needs_approval` only create a request.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.config import get_int
from identity.models import InviteLink, InvitePurpose, InviteRequest, Person
from identity.sessions import hash_key
from org.access import can

# Who may create a link for each purpose; and whether using it only records a request.
CREATE_PERMISSION: dict[str, str | None] = {
    InvitePurpose.ADD_COLLEAGUE: None,  # anyone, for themselves; the supervisor approves later
    InvitePurpose.JOIN_CHANNEL: "channel.create",
    InvitePurpose.JOIN_COLLAB: "collab.create",
    InvitePurpose.ACTIVATE_ACCOUNT: "people.manage",
    InvitePurpose.REGISTER_KIOSK: "settings.manage",
}
ALWAYS_NEEDS_APPROVAL = {InvitePurpose.ADD_COLLEAGUE}

# Other apps react to a used link (e.g. work: a colleague request). Registered in AppConfig.ready().
OnUse = Callable[[InviteLink, Person, "InviteRequest | None"], None]
ON_USE: dict[str, OnUse] = {}


def register_on_use(purpose: str, handler: OnUse) -> None:
    ON_USE[purpose] = handler


class InviteError(ValueError):
    """Message is safe to show (Persian) and does not say why a token is unknown."""


@dataclass
class Created:
    link: InviteLink
    token: str


def may_create(actor: Person, purpose: str) -> bool:
    if purpose not in CREATE_PERMISSION:
        return False
    perm = CREATE_PERMISSION[purpose]
    return actor.is_active and (perm is None or can(actor, perm))


@transaction.atomic
def create_invite(
    *, actor: Person, purpose: str, target_type: str, target_id: str, needs_approval: bool = False
) -> Created:
    if not may_create(actor, purpose):
        raise InviteError("شما نمی‌توانید برای این کار لینک بسازید.")
    if not target_type or not str(target_id):
        raise InviteError("هدف لینک مشخص نیست.")
    token = secrets.token_urlsafe(32)  # 32 bytes = 256 bits
    link = InviteLink.objects.create(
        token_hash=hash_key(token),
        purpose=purpose,
        target_type=target_type,
        target_id=str(target_id),
        created_by=actor,
        expires_at=timezone.now() + timedelta(hours=min(24, get_int("invite.ttl_hours"))),
        needs_approval=needs_approval or purpose in ALWAYS_NEEDS_APPROVAL,
    )
    log_event(
        "invite.created",
        actor=actor,
        obj=link,
        after={
            "purpose": purpose,
            "target": f"{target_type}:{target_id}",
            "needs_approval": link.needs_approval,
        },
    )
    return Created(link=link, token=token)


def find(token: str) -> InviteLink | None:
    return InviteLink.objects.filter(token_hash=hash_key(token)).first()


def is_usable(link: InviteLink) -> bool:
    return link.used_at is None and link.revoked_at is None and link.expires_at > timezone.now()


@transaction.atomic
def claim(token: str, person: Person) -> InviteLink:
    """Mark the link used by `person` with one conditional UPDATE. Raises InviteError if it is not usable."""
    now = timezone.now()
    token_hash = hash_key(token)
    updated = InviteLink.objects.filter(
        token_hash=token_hash, used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=now
    ).update(used_at=now, used_by=person)
    if updated != 1:
        raise InviteError("این لینک معتبر نیست، منقضی شده یا قبلاً استفاده شده است.")
    link = InviteLink.objects.get(token_hash=token_hash)
    log_event("invite.used", actor=person, obj=link, after={"purpose": link.purpose})
    return link


@transaction.atomic
def use_invite(token: str, person: Person) -> tuple[InviteLink, InviteRequest | None]:
    """Use a link as a logged-in person. needs_approval -> only a pending request is created."""
    found = find(token)
    if (
        found is not None
        and found.purpose == InvitePurpose.ACTIVATE_ACCOUNT
        and str(person.pk) != found.target_id
    ):
        # checked before claim(): a wrong account must not use the link up
        raise InviteError("این لینک برای حساب دیگری ساخته شده است.")
    link = claim(token, person)
    request = None
    if link.needs_approval:
        request = InviteRequest.objects.create(link=link, person=person)
        log_event("invite.request_created", actor=person, obj=request, after={"purpose": link.purpose})
    handler = ON_USE.get(link.purpose)
    if handler is not None:
        handler(link, person, request)
    return link, request


@transaction.atomic
def revoke(*, actor: Person, link: InviteLink) -> None:
    if link.created_by_id != actor.pk and not can(actor, "people.manage"):
        raise InviteError("فقط سازنده لینک می‌تواند آن را ابطال کند.")
    updated = InviteLink.objects.filter(pk=link.pk, used_at__isnull=True, revoked_at__isnull=True).update(
        revoked_at=timezone.now()
    )
    if updated:
        log_event("invite.revoked", actor=actor, obj=link)


def active_links(person: Person) -> list[InviteLink]:
    now = timezone.now()
    return list(
        InviteLink.objects.filter(
            created_by=person, used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=now
        ).order_by("-created_at")
    )
