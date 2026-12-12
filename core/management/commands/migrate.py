"""`migrate` that always runs as the table owner (DATABASE_OWNER_URL).

The runtime app role must not own the tables (or RLS would not apply to it), so it cannot
run DDL. This wrapper swaps the connection credentials to the owner before migrating.
"""

from typing import Any

from django.conf import settings
from django.core.management.commands.migrate import Command as DjangoMigrate
from django.db import connections


class Command(DjangoMigrate):
    def handle(self, *args: Any, **options: Any) -> None:
        owner = settings.DATABASE_OWNER
        conn = connections[options.get("database") or "default"]
        if owner and conn.settings_dict.get("USER") != owner.get("USER"):
            conn.close()
            for key in ("NAME", "USER", "PASSWORD", "HOST", "PORT"):
                if key in owner:
                    conn.settings_dict[key] = owner[key]
        super().handle(*args, **options)
