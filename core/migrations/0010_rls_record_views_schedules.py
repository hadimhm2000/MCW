"""RLS for record_views (a person sees the views they made) and report_schedules (owner only)."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SYS = "kh_is_system()"
TABLES = {
    "record_views": f"{SYS} OR viewer_id = kh_current_person()",
    "report_schedules": f"{SYS} OR owner_id = kh_current_person()",
}


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table, using in TABLES.items():
            cur.execute(enable_rls_sql(table, using, write_check=SYS))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in TABLES:
            cur.execute(disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [("core", "0009_report_schedule_state")]

    operations = [migrations.RunPython(forwards, backwards)]
