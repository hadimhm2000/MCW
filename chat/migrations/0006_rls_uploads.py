"""RLS on chat_uploads: a person sees only his/her own unfinished uploads."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

OWN = "kh_is_system() OR person_id = kh_current_person()"


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("chat_uploads", OWN))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(disable_rls_sql("chat_uploads"))


class Migration(migrations.Migration):
    dependencies = [("chat", "0005_chat_uploads")]

    operations = [migrations.RunPython(forwards, backwards)]
