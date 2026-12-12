"""RLS for letters (see letters/sql/rls_letters_0002.sql) and the reply-deadline follow-up ladder."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_letters_0002.sql"
ME = "kh_current_person()"
SYS = "kh_is_system()"

POLICIES: dict[str, tuple[str, str]] = {
    "letters": (f"{SYS} OR kh_can_see_letter(id)", f"{SYS} OR (sender_id = {ME} AND status = 'draft')"),
    "letter_recipients": (f"{SYS} OR kh_can_see_letter(letter_id)", SYS),
    "letter_actions": (f"{SYS} OR kh_can_see_letter(letter_id)", SYS),
    "letter_files": (f"{SYS} OR kh_can_see_letter(letter_id)", SYS),
    "letter_counters": (SYS, SYS),
}
RULES = (
    ("یادآوری مهلت پاسخ نامه", "remind_before_minutes", -1, "self", False),
    ("هشدار به سرپرست: مهلت پاسخ نامه گذشت", "supervisor_after_minutes", 1, "supervisor", True),
)


def forwards(apps: Any, schema_editor: Any) -> None:
    role = '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cur:
        cur.execute(SQL_FILE.read_text(encoding="utf-8"))
        for table, (using, write) in POLICIES.items():
            cur.execute(enable_rls_sql(table, using, write_check=write))
        cur.execute("REVOKE ALL ON FUNCTION kh_can_see_letter(bigint) FROM PUBLIC")
        cur.execute(f"GRANT EXECUTE ON FUNCTION kh_can_see_letter(bigint) TO {role}")
        cur.execute(
            "CREATE OR REPLACE FUNCTION kh_letter_action_append_only() RETURNS trigger LANGUAGE plpgsql AS $$"
            " BEGIN RAISE EXCEPTION 'letter_actions are append-only'; END $$;"
            " DROP TRIGGER IF EXISTS kh_letter_action_append_only ON letter_actions;"
            " CREATE TRIGGER kh_letter_action_append_only BEFORE UPDATE OR DELETE ON letter_actions"
            " FOR EACH ROW EXECUTE FUNCTION kh_letter_action_append_only();"
        )
    rule = apps.get_model("shift", "EscalationRule")
    for order, (name, field, sign, target, records) in enumerate(RULES):
        rule.objects.create(
            kind="letter_deadline",
            name=name,
            setting_key="escalation.letter",
            setting_field=field,
            offset_minutes=sign,
            target=target,
            records_delay=records,
            sort_order=order,
        )


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))
        cur.execute("DROP TRIGGER IF EXISTS kh_letter_action_append_only ON letter_actions")
        cur.execute("DROP FUNCTION IF EXISTS kh_can_see_letter(bigint)")
    apps.get_model("shift", "EscalationRule").objects.filter(kind="letter_deadline").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("letters", "0001_initial"),
        ("shift", "0004_letter_late_kind"),
        ("forms", "0007_rls_prints"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
