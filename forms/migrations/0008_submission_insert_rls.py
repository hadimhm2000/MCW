"""Let a person read back the draft they have just created.

`INSERT ... RETURNING` checks the read policy on the new row. The policy called
`kh_can_see_submission(id)`, whose query cannot see a row inserted by the same
statement, so every "start filling a form" failed for normal users. The submitter
test is now inline. Policy-only change: no data is touched.
"""

from typing import Any

from django.db import migrations

from core.rls import enable_rls_sql

ME = "kh_current_person()"
WRITE = f"kh_is_system() OR submitter_id = {ME}"
OLD = "kh_is_system() OR kh_can_see_submission(id)"
NEW = f"kh_is_system() OR submitter_id = {ME} OR kh_can_see_submission(id)"


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("submissions", NEW, write_check=WRITE))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("submissions", OLD, write_check=WRITE))


class Migration(migrations.Migration):
    dependencies = [("forms", "0007_rls_prints")]

    operations = [migrations.RunPython(forwards, backwards)]
