"""RLS on notifications, notification preferences and push subscriptions: each person sees only
his/her own rows. Notifications for other people are created by trusted server code (system context)."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

OWN = "kh_is_system() OR person_id = kh_current_person()"
TABLES = ("notifications", "notification_prefs", "push_subscriptions")


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in TABLES:
            cur.execute(enable_rls_sql(table, OWN))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in TABLES:
            cur.execute(disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [("core", "0005_push_subscriptions")]

    operations = [migrations.RunPython(forwards, backwards)]
