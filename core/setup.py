"""First-run setup: is it needed, and the single transaction that finishes it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.config import set_setting
from core.configio import apply_config, read_pack
from core.rls import system_context
from identity.models import Credential, Person
from org import services as org_services
from org.models import PermissionTemplate, PersonPosition, Position, Unit
from org.permissions_catalog import CEO_EXTRA

_DONE_CACHE = {"done": False}


def setup_needed() -> bool:
    """True while no active person holds a post with the admin template."""
    if _DONE_CACHE["done"]:
        return False
    with system_context():
        today = timezone.localdate()
        has_admin = PersonPosition.objects.filter(
            position__template__code="admin",
            position__status="active",
            person__status="active",
            starts_on__lte=today,
            ends_on__isnull=True,
        ).exists()
    if has_admin:
        _DONE_CACHE["done"] = True
    return not has_admin


def reset_cache() -> None:
    _DONE_CACHE["done"] = False


@dataclass
class SetupData:
    factory_name: str
    logo_file_id: int | None
    pack: str
    employee_code: str
    first_name: str
    last_name: str
    phone: str
    pin_hash: str
    totp_secret: str
    ceo_title: str
    use_pack_ceo: bool


def _ceo_template() -> PermissionTemplate:
    tpl = PermissionTemplate.objects.filter(code="ceo").first()
    if tpl:
        return tpl
    upstream = PermissionTemplate.objects.get(code="upstream")
    tpl = PermissionTemplate.objects.create(code="ceo", name="مدیرعامل", base_scope="all", is_system=False)
    keys = set(upstream.permissions.values_list("key", flat=True)) | set(CEO_EXTRA)
    from org.models import Permission, TemplatePermission

    for perm in Permission.objects.filter(key__in=keys):
        TemplatePermission.objects.create(template=tpl, permission=perm)
    return tpl


@transaction.atomic
def finish_setup(data: SetupData) -> tuple[Person, list[str]]:
    """Create everything in one transaction. Returns the admin and their recovery codes."""
    from identity.mfa import make_recovery_codes, set_totp

    with system_context():
        if not setup_needed():
            raise RuntimeError("Setup has already been completed.")
        set_setting("factory.name", data.factory_name, actor=None)
        if data.logo_file_id:
            set_setting("factory.logo_file_id", data.logo_file_id, actor=None)
        apply_config(read_pack(data.pack), actor=None, source=f"pack:{data.pack}")

        # CEO post: use the chosen one from the pack, or build board -> CEO.
        pack_ceo = (
            Position.objects.filter(level="ceo", is_board=False, status="active").order_by("id").first()
        )
        if data.use_pack_ceo and pack_ceo is not None:
            ceo = pack_ceo
            if data.ceo_title and data.ceo_title != ceo.title:
                org_services.update_position(actor=None, position=ceo, title=data.ceo_title)
        else:
            board_unit = Unit.objects.create(name="هیئت مدیره", kind="board")
            board_tpl = PermissionTemplate.objects.get(code="upstream")
            board = org_services.create_position(
                actor=None,
                unit=board_unit,
                title="هیئت مدیره",
                level="ceo",
                template_id=board_tpl.pk,
                parent=None,
                is_board=True,
            )
            ceo = org_services.create_position(
                actor=None,
                unit=board_unit,
                title=data.ceo_title or "مدیرعامل",
                level="ceo",
                template_id=_ceo_template().pk,
                parent=board,
            )
        # Admin post: the pack's admin post if any, otherwise a new one under the CEO.
        admin_tpl = PermissionTemplate.objects.get(code="admin")
        admin_post = Position.objects.filter(template=admin_tpl, status="active").order_by("id").first()
        if admin_post is None:
            admin_post = org_services.create_position(
                actor=None,
                unit=ceo.unit,
                title="ادمین سیستم",
                level="expert",
                template_id=admin_tpl.pk,
                parent=ceo,
            )
        admin = Person.objects.create(
            employee_code=data.employee_code,
            first_name=data.first_name,
            last_name=data.last_name,
            phone=data.phone,
        )
        Credential.objects.create(person=admin, pin_hash=data.pin_hash)
        PersonPosition.objects.create(person=admin, position=admin_post, is_primary=True)
        set_totp(admin, data.totp_secret)
        codes = make_recovery_codes(admin)
        log_event(
            "setup.completed",
            actor=admin,
            obj=admin,
            after={
                "factory_name": data.factory_name,
                "pack": data.pack,
                "ceo_position": ceo.pk,
                "admin_position": admin_post.pk,
            },
        )
    _DONE_CACHE["done"] = True
    return admin, codes


def ceo_candidates(pack: str) -> list[dict[str, Any]]:
    """CEO-level posts that the chosen pack would create (for the wizard's CEO step)."""
    data = read_pack(pack)
    return [p for p in data.get("positions", []) if p.get("level") == "ceo" and not p.get("is_board")]
