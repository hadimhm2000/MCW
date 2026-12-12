"""RLS for letterheads and print logs (step 3.9)."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

ME = "kh_current_person()"
SYS = "kh_is_system()"
MANAGE = f"kh_has_perm({ME}, 'letterhead.manage')"
PRINT = f"kh_has_perm({ME}, 'print.official')"
AUDIT = f"kh_has_perm({ME}, 'audit.view')"

POLICIES = {
    "letterheads": (f"{SYS} OR {MANAGE} OR {PRINT}", f"{SYS} OR {MANAGE}"),
    "print_logs": (f"{SYS} OR person_id = {ME} OR {AUDIT}", f"{SYS} OR person_id = {ME}"),
}


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table, (using, write) in POLICIES.items():
            cur.execute(enable_rls_sql(table, using, write_check=write))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [("forms", "0006_letterheads_prints")]

    operations = [migrations.RunPython(forwards, backwards)]
