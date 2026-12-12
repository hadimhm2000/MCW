"""RLS for shared multi-person tasks (step 3.5): creator, members and those who may see a member
(their supervisors up the tree) read; members write their own rows."""

from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

FUNCTION = """
CREATE OR REPLACE FUNCTION kh_can_see_collab(prj bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND (
        EXISTS (SELECT 1 FROM collab_projects p WHERE p.id = prj AND p.creator_id = kh_current_person())
        OR EXISTS (SELECT 1 FROM collab_members m WHERE m.project_id = prj AND m.status <> 'rejected'
                   AND (m.person_id = kh_current_person()
                        OR kh_can_see_person(kh_current_person(), m.person_id))))
$$;
"""
ME = "kh_current_person()"
POLICIES = {
    "collab_projects": ("kh_is_system() OR kh_can_see_collab(id)", f"kh_is_system() OR creator_id = {ME}"),
    "collab_members": (
        "kh_is_system() OR kh_can_see_collab(project_id)",
        f"kh_is_system() OR person_id = {ME} OR kh_can_see_collab(project_id)",
    ),
    "collab_items": (
        "kh_is_system() OR kh_can_see_collab(project_id)",
        f"kh_is_system() OR person_id = {ME}",
    ),
}


def forwards(apps: Any, schema_editor: Any) -> None:
    role = '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cur:
        cur.execute(FUNCTION)
        for table, (using, write) in POLICIES.items():
            cur.execute(enable_rls_sql(table, using, write_check=write))
        cur.execute("REVOKE ALL ON FUNCTION kh_can_see_collab(bigint) FROM PUBLIC")
        cur.execute(f"GRANT EXECUTE ON FUNCTION kh_can_see_collab(bigint) TO {role}")


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [("work", "0003_rls_duty_acks")]

    operations = [migrations.RunPython(forwards, backwards)]
