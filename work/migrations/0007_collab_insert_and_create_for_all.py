"""Fix «ساخت کار مشترک» (HTTP 500) and let every person start a shared task.

1. INSERT ... RETURNING on collab_projects also checks the SELECT policy. That policy only looked the
   project up through kh_can_see_collab(id), which cannot see the row being inserted, so every create
   failed for the app role. The creator now passes the SELECT policy directly. Policy-only change.
2. Additive data change: the system templates built on «اجرایی» get the permission collab.create
   (map 8.2: «هر کاربر درگیر کار، ساخت کار مشترک را می‌زند»). Nothing is removed; admins may still edit.
"""

from typing import Any

from django.db import migrations

from core.rls import enable_rls_sql

ME = "kh_current_person()"
OLD_READ = "kh_is_system() OR kh_can_see_collab(id)"
NEW_READ = f"kh_is_system() OR creator_id = {ME} OR kh_can_see_collab(id)"
WRITE = f"kh_is_system() OR creator_id = {ME}"
TEMPLATES = ("executive", "secretariat")


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("collab_projects", NEW_READ, write_check=WRITE))
    permission = apps.get_model("org", "Permission").objects.filter(key="collab.create").first()
    if permission is None:
        return
    link = apps.get_model("org", "TemplatePermission")
    for tpl in apps.get_model("org", "PermissionTemplate").objects.filter(code__in=TEMPLATES):
        link.objects.get_or_create(template=tpl, permission=permission)


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(enable_rls_sql("collab_projects", OLD_READ, write_check=WRITE))


class Migration(migrations.Migration):
    dependencies = [("work", "0006_colleague_other_side_rls"), ("org", "0007_duty_dates_and_done")]

    operations = [migrations.RunPython(forwards, backwards)]
