"""System check: the runtime DB user must not be able to bypass Row-Level Security."""

from typing import Any

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.db import connection
from django.db.utils import OperationalError, ProgrammingError


@register(Tags.database, deploy=True)
def rls_role_check(app_configs: Any = None, **kwargs: Any) -> list[Any]:
    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT r.rolsuper, r.rolbypassrls, "
                "EXISTS (SELECT 1 FROM pg_tables WHERE tablename = 'persons' AND tableowner = current_user) "
                "FROM pg_roles r WHERE r.rolname = current_user"
            )
            row = cur.fetchone()
    except (OperationalError, ProgrammingError):
        return []
    if not row:
        return []
    is_super, bypass, owns = row
    if is_super or bypass or owns:
        level = Warning if settings.DEBUG else Error
        return [
            level(
                "The runtime database user can bypass Row-Level Security (superuser, BYPASSRLS or table owner).",
                hint="Set DATABASE_URL to the app role (DB_APP_ROLE) and DATABASE_OWNER_URL to the owner.",
                id="karghahyar.E001",
            )
        ]
    return []
