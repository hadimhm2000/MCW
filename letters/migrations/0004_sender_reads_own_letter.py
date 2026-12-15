"""Let the sender read the row of their own letter directly in the letters policy.

Creating a draft failed with "new row violates row-level security policy for table letters":
Django inserts with RETURNING id, PostgreSQL checks the SELECT policy on the returned row, and
kh_can_see_letter() (a STABLE function) cannot see a row inserted by the same statement.
Reading `sender_id` from the row itself fixes it. Policy-only change: no data is touched.
"""

from typing import Any

from django.db import migrations

from core.rls import enable_rls_sql

ME = "kh_current_person()"
SYS = "kh_is_system()"
WRITE = f"{SYS} OR (sender_id = {ME} AND status = 'draft')"
OLD = f"{SYS} OR kh_can_see_letter(id)"
NEW = f"{SYS} OR sender_id = {ME} OR kh_can_see_letter(id)"


def _apply(schema_editor: Any, using: str) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("letters", using, write_check=WRITE))


def forwards(apps: Any, schema_editor: Any) -> None:
    _apply(schema_editor, NEW)


def backwards(apps: Any, schema_editor: Any) -> None:
    _apply(schema_editor, OLD)


class Migration(migrations.Migration):
    dependencies = [("letters", "0003_recipients_delete_grant")]

    operations = [migrations.RunPython(forwards, backwards)]
