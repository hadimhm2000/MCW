"""Let the app role remove people from a draft letter's To/Cc list.

New tables get SELECT/INSERT/UPDATE only (core 0003), but editing a draft's
recipients removes rows, so saving or sending any letter failed with
"permission denied for table letter_recipients". Grant-only change: no data is touched.
"""

from typing import Any

from django.conf import settings
from django.db import migrations


def _role() -> str:
    return '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(f"GRANT DELETE ON letter_recipients TO {_role()}")


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(f"REVOKE DELETE ON letter_recipients FROM {_role()}")


class Migration(migrations.Migration):
    dependencies = [("letters", "0002_rls_and_rules")]

    operations = [migrations.RunPython(forwards, backwards)]
