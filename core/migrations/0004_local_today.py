"""Use the factory's local date (TIME_ZONE) instead of the DB session's UTC date in RLS helpers."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_0004_local_today.sql"


def forwards(apps: Any, schema_editor: Any) -> None:
    tz = str(settings.TIME_ZONE).replace("'", "")
    schema_editor.execute(SQL_FILE.read_text(encoding="utf-8").replace("__KH_TZ__", tz))


class Migration(migrations.Migration):
    dependencies = [("core", "0003_rls_roles_and_policies")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
