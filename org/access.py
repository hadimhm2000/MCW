"""Permission checks: `can(person, permission, obj=None)` and effective scope.

Default is DENY: an inactive or missing person can do nothing, an unknown code is never granted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.utils import timezone

from org.models import SCOPE_RANK, Delegation, PersonPermissionOverride, Position, Scope, TemplatePermission

if TYPE_CHECKING:
    from identity.models import Person

_CACHE_ATTR = "_kh_access_cache"


def acting_positions(person: Person) -> list[Position]:
    """Positions a person holds now: open assignments plus active delegations (section 3.7)."""
    today = timezone.localdate()
    now = timezone.now()
    held = Position.objects.filter(
        status="active",
        assignments__person=person,
        assignments__starts_on__lte=today,
    ).filter(Q(assignments__ends_on__isnull=True) | Q(assignments__ends_on__gte=today))
    delegated_ids = Delegation.objects.filter(
        delegate_person=person, from_at__lte=now, to_at__gt=now, revoked_at__isnull=True
    ).values_list("position_id", flat=True)
    delegated = Position.objects.filter(status="active", pk__in=delegated_ids)
    return list((held | delegated).distinct().select_related("template"))


def _compute(person: Person) -> tuple[frozenset[str], str]:
    if person is None or not getattr(person, "is_active", False):
        return frozenset(), Scope.SELF
    positions = acting_positions(person)
    template_ids = {p.template_id for p in positions if p.template.status == "active"}
    perms = set(
        TemplatePermission.objects.filter(template_id__in=template_ids).values_list(
            "permission__key", flat=True
        )
    )
    now = timezone.now()
    overrides = PersonPermissionOverride.objects.filter(person=person, revoked_at__isnull=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    )
    grants: set[str] = set()
    revokes: set[str] = set()
    for key, effect in overrides.values_list("permission__key", "effect"):
        (grants if effect == "grant" else revokes).add(key)
    perms = (perms | grants) - revokes  # revocation always wins

    scope = Scope.SELF.value
    for p in positions:
        if p.template.status == "active" and SCOPE_RANK[p.template.base_scope] > SCOPE_RANK[scope]:
            scope = p.template.base_scope
    if person.scope_override in SCOPE_RANK:
        scope = person.scope_override
    return frozenset(perms), scope


def _cached(person: Person) -> tuple[frozenset[str], str]:
    cache = getattr(person, _CACHE_ATTR, None)
    if cache is None:
        cache = _compute(person)
        setattr(person, _CACHE_ATTR, cache)
    return cache


def clear_cache(person: Person) -> None:
    if hasattr(person, _CACHE_ATTR):
        delattr(person, _CACHE_ATTR)


def effective_permissions(person: Person | None) -> frozenset[str]:
    if person is None:
        return frozenset()
    return _cached(person)[0]


def effective_scope(person: Person | None) -> str:
    if person is None:
        return Scope.SELF
    return _cached(person)[1]


def can(person: Person | None, permission: str, obj: Any = None) -> bool:
    """True only if the active person holds `permission` (and may see `obj`, when given)."""
    if person is None or permission not in effective_permissions(person):
        return False
    if obj is not None:
        from identity.models import Person as PersonModel

        if isinstance(obj, PersonModel):
            from org.visibility import can_see_person

            return can_see_person(person, obj)
    return True
