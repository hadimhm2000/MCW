"""Row-Level Security for requests, tasks and colleagues (phase 2)."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_work_0002.sql"

ME = "kh_current_person()"
POLICIES = {
    "requests": f"kh_is_system() OR kh_can_see_request({ME}, id)",
    "tasks": f"kh_is_system() OR kh_can_see_task({ME}, id)",
    "task_transfers": f"kh_is_system() OR kh_can_see_task({ME}, task_id)",
    "colleagues": (
        f"kh_is_system() OR person_id = {ME} OR colleague_id = {ME} OR kh_can_see_person({ME}, person_id)"
    ),
}


def forwards(apps: Any, schema_editor: Any) -> None:
    role = '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cur:
        cur.execute(SQL_FILE.read_text(encoding="utf-8"))
        for table, using in POLICIES.items():
            cur.execute(enable_rls_sql(table, using))
        for fn in (
            "kh_acts_in(bigint, bigint)",
            "kh_can_see_request(bigint, bigint)",
            "kh_can_see_task(bigint, bigint)",
        ):
            cur.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
            cur.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {role}")


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))
        cur.execute(
            "DROP FUNCTION IF EXISTS kh_can_see_task(bigint, bigint);"
            "DROP FUNCTION IF EXISTS kh_can_see_request(bigint, bigint);"
            "DROP FUNCTION IF EXISTS kh_acts_in(bigint, bigint);"
        )


class Migration(migrations.Migration):
    dependencies = [("work", "0001_initial"), ("core", "0004_local_today")]

    operations = [migrations.RunPython(forwards, backwards)]
