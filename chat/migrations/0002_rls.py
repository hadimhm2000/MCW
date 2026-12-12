"""Row-Level Security on every chat table (step 3.1). See chat/sql/rls_chat_0002.sql."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_chat_0002.sql"

ME = "kh_current_person()"
SYS = "kh_is_system()"
ROOM_READ = (
    "((channel_id IS NOT NULL AND kh_can_read_channel(channel_id))"
    " OR (conversation_id IS NOT NULL AND kh_in_conversation(conversation_id)))"
)
ROOM_WRITE = (
    "((channel_id IS NOT NULL AND kh_can_write_channel(channel_id))"
    " OR (conversation_id IS NOT NULL AND kh_in_conversation(conversation_id)))"
)

# table -> (read, write)
POLICIES: dict[str, tuple[str, str]] = {
    "spaces": (
        f"{SYS} OR owner_id = {ME} OR EXISTS (SELECT 1 FROM channels c WHERE c.space_id = spaces.id"  # noqa: S608
        " AND kh_can_read_channel(c.id))",
        f"{SYS} OR owner_id = {ME}",
    ),
    "channels": (f"{SYS} OR owner_id = {ME} OR kh_can_read_channel(id)", f"{SYS} OR owner_id = {ME}"),
    "channel_members": (
        f"{SYS} OR person_id = {ME} OR kh_can_read_channel(channel_id)",
        f"{SYS} OR kh_channel_manager(channel_id) OR person_id = {ME}",
    ),
    "conversations": (
        f"{SYS} OR kh_in_conversation(id) OR created_by_id = {ME}",
        f"{SYS} OR created_by_id = {ME}",
    ),
    "conversation_members": (
        f"{SYS} OR person_id = {ME} OR kh_in_conversation(conversation_id)",
        f"{SYS} OR person_id = {ME} OR kh_conversation_creator(conversation_id)",
    ),
    "messages": (f"{SYS} OR {ROOM_READ}", f"{SYS} OR (sender_id = {ME} AND {ROOM_WRITE})"),
    "message_versions": (
        f"{SYS} OR (by_id = {ME} AND kh_can_read_message(message_id))",
        f"{SYS} OR (by_id = {ME} AND kh_message_sender(message_id) = {ME})",
    ),
    "message_files": (
        f"{SYS} OR kh_can_read_message(message_id)",
        f"{SYS} OR kh_message_sender(message_id) = {ME}",
    ),
    "message_reactions": (
        f"{SYS} OR kh_can_read_message(message_id)",
        f"{SYS} OR (person_id = {ME} AND kh_can_read_message(message_id))",
    ),
    "message_pins": (
        f"{SYS} OR kh_can_read_message(message_id)",
        f"{SYS} OR (pinned_by_id = {ME} AND kh_can_read_message(message_id))",
    ),
    "mentions": (
        f"{SYS} OR person_id = {ME} OR kh_can_read_message(message_id)",
        f"{SYS} OR kh_message_sender(message_id) = {ME}",
    ),
    "chat_prefs": (f"{SYS} OR person_id = {ME}", f"{SYS} OR person_id = {ME}"),
}

FUNCTIONS = (
    "kh_in_channel(bigint)",
    "kh_can_read_channel(bigint)",
    "kh_channel_manager(bigint)",
    "kh_can_write_channel(bigint)",
    "kh_in_conversation(bigint)",
    "kh_conversation_creator(bigint)",
    "kh_can_read_message(bigint)",
    "kh_message_sender(bigint)",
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
    dependencies = [("chat", "0001_initial"), ("core", "0008_rls_client_operations")]

    operations = [migrations.RunPython(forwards, backwards)]
