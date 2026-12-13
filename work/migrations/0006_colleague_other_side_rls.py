"""Let the colleague's own supervisor read a cross-unit colleague request too.

A request needs both sides' approval, but the policy only checked the requester's side,
so the other side's supervisor got "not found". Policy-only change: no data is touched.
"""

from typing import Any

from django.db import migrations

from core.rls import enable_rls_sql

ME = "kh_current_person()"
OLD = f"kh_is_system() OR person_id = {ME} OR colleague_id = {ME} OR kh_can_see_person({ME}, person_id)"
NEW = OLD + f" OR kh_can_see_person({ME}, colleague_id)"


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("colleagues", NEW))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("colleagues", OLD))


class Migration(migrations.Migration):
    dependencies = [("work", "0005_personal_todos")]

    operations = [migrations.RunPython(forwards, backwards)]
