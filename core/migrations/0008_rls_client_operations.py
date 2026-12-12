"""RLS: a person sees only his/her own offline operations."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

OWN = "kh_is_system() OR person_id = kh_current_person()"


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("client_operations", OWN))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(disable_rls_sql("client_operations"))


class Migration(migrations.Migration):
    dependencies = [("core", "0007_client_operations")]

    operations = [migrations.RunPython(forwards, backwards)]
