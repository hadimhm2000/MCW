"""RLS on duty acknowledgements: a person sees his/her own «دیدم» and those of people he/she may see."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

USING = (
    "kh_is_system() OR person_id = kh_current_person() OR kh_can_see_person(kh_current_person(), person_id)"
)
WRITE = "kh_is_system() OR person_id = kh_current_person()"


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("duty_acks", USING, write_check=WRITE))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(disable_rls_sql("duty_acks"))


class Migration(migrations.Migration):
    dependencies = [("work", "0002_rls")]

    operations = [migrations.RunPython(forwards, backwards)]
