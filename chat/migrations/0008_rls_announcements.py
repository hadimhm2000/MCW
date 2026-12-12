"""RLS for public announcements (step 3.4). See chat/sql/rls_chat_0008.sql."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_chat_0008.sql"
ME = "kh_current_person()"
SYS = "kh_is_system()"
GRANTER = f"kh_has_perm({ME}, 'announce.grant')"

POLICIES: dict[str, tuple[str, str]] = {
    "announcements": (
        f"{SYS} OR kh_can_see_announcement(id)",
        f"{SYS} OR (author_id = {ME} AND kh_can_announce({ME}))",
    ),
    "announcement_reads": (
        f"{SYS} OR person_id = {ME} OR kh_can_announce({ME})",
        f"{SYS} OR person_id = {ME}",
    ),
    "announcement_posters": (f"{SYS} OR person_id = {ME} OR {GRANTER}", f"{SYS} OR {GRANTER}"),
    "announcement_comments": (
        f"{SYS} OR kh_can_see_announcement(announcement_id)",
        f"{SYS} OR (person_id = {ME} AND kh_can_see_announcement(announcement_id))",
    ),
    "announcement_reactions": (
        f"{SYS} OR kh_can_see_announcement(announcement_id)",
        f"{SYS} OR (person_id = {ME} AND kh_can_see_announcement(announcement_id))",
    ),
}
FUNCTIONS = (
    "kh_can_announce(bigint)",
    "kh_in_announcement_target(bigint, bigint)",
    "kh_can_see_announcement(bigint)",
)


def forwards(apps: Any, schema_editor: Any) -> None:
    role = '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cur:
        cur.execute(SQL_FILE.read_text(encoding="utf-8"))
        for table, (using, write) in POLICIES.items():
            cur.execute(enable_rls_sql(table, using, write_check=write))
        for fn in FUNCTIONS:
            cur.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
            cur.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {role}")


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [("chat", "0007_announcements"), ("core", "0004_local_today")]

    operations = [migrations.RunPython(forwards, backwards)]
