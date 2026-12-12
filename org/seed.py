"""Idempotent seeding of system permission data."""

from __future__ import annotations

from typing import Any

from org.permissions_catalog import PERMISSIONS, TEMPLATES


def seed_permissions(
    permission_model: Any = None, template_model: Any = None, link_model: Any = None
) -> None:
    """Create/update permission codes and the 8 system templates. Safe to run many times.

    Models can be passed in so that data migrations use historical models.
    """
    if permission_model is None:
        from org.models import Permission, PermissionTemplate, TemplatePermission

        permission_model, template_model, link_model = Permission, PermissionTemplate, TemplatePermission
    if template_model is None or link_model is None:
        raise ValueError("Pass all three models or none.")

    by_key = {}
    for key, title, sensitive in PERMISSIONS:
        perm, _ = permission_model.objects.update_or_create(
            key=key, defaults={"title": title, "sensitive": sensitive}
        )
        by_key[key] = perm
    for code, (name, scope, keys) in TEMPLATES.items():
        tpl, _ = template_model.objects.update_or_create(
            code=code, defaults={"name": name, "base_scope": scope, "is_system": True}
        )
        wanted = {by_key[k].pk for k in keys}
        current = set(link_model.objects.filter(template=tpl).values_list("permission_id", flat=True))
        link_model.objects.filter(template=tpl, permission_id__in=current - wanted).delete()
        link_model.objects.bulk_create(
            [link_model(template=tpl, permission_id=pid) for pid in sorted(wanted - current)]
        )
