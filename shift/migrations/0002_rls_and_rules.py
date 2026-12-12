"""Row-Level Security for handovers and delay records, and the default escalation ladders.

Default ladders follow decision 9; their times are read from the settings table (setting_key),
so the admin edits them in one place.
"""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_shift_0002.sql"

ME = "kh_current_person()"
POLICIES = {
    "handovers": f"kh_is_system() OR kh_can_see_handover({ME}, id)",
    "handover_items": f"kh_is_system() OR kh_can_see_handover({ME}, handover_id)",
    "handover_receipts": f"kh_is_system() OR kh_can_see_handover({ME}, handover_id)",
    "delay_records": f"kh_is_system() OR person_id = {ME} OR kh_can_see_person({ME}, person_id)",
}

# kind, name, setting_key, setting_field, sign, priority, target, repeat, records_delay, marks_delayed
DEFAULT_RULES = (
    (
        "task_unseen",
        "یادآوری کار دیده‌نشده",
        "escalation.task",
        "remind_unseen_minutes",
        1,
        "",
        "self",
        None,
        False,
        False,
    ),
    (
        "task_unseen",
        "هشدار به سرپرست: کار دیده‌نشده",
        "escalation.task",
        "supervisor_unseen_minutes",
        1,
        "normal,important",
        "supervisor",
        None,
        False,
        False,
    ),
    (
        "task_unseen",
        "هشدار به سرپرست: کار فوری دیده‌نشده",
        "escalation.task",
        "supervisor_unseen_urgent_minutes",
        1,
        "urgent",
        "supervisor",
        None,
        False,
        False,
    ),
    ("task_overdue", "کار دارای تأخیر", "", "", 0, "", "self", None, True, True),
    (
        "task_overdue",
        "هشدار به بالادست بعدی: ادامه تأخیر",
        "escalation.task",
        "next_superior_after_due_minutes",
        1,
        "",
        "next_superior",
        None,
        False,
        False,
    ),
    (
        "approval_pending",
        "یادآوری تأیید درخواست",
        "escalation.approval",
        "remind_minutes",
        1,
        "",
        "supervisor",
        None,
        False,
        False,
    ),
    (
        "approval_pending",
        "هشدار به بالادست بعدی: تأیید معطل",
        "escalation.approval",
        "next_superior_minutes",
        1,
        "",
        "next_superior",
        None,
        True,
        False,
    ),
    (
        "handover_submit",
        "یادآوری ثبت تحویل شیفت",
        "shift.reminders",
        "before_end_minutes",
        -1,
        "",
        "self",
        None,
        False,
        False,
    ),
    ("handover_submit", "هشدار به سرپرست: تحویل ثبت نشده", "", "", 0, "", "supervisor", None, False, False),
    ("handover_submit", "یادآوری دوباره به فرد", "", "", 0, "", "self", None, False, False),
    (
        "handover_submit",
        "ثبت تأخیر تحویل و تکرار هشدار به سرپرست",
        "shift.reminders",
        "late_after_minutes",
        1,
        "",
        "supervisor",
        30,
        True,
        False,
    ),
    ("handover_read", "یادآوری «خوانده شد»", "", "", 0, "", "self", None, False, False),
    ("handover_read", "هشدار به سرپرست: تحویل خوانده نشده", "", "", 0, "", "supervisor", None, False, False),
    (
        "handover_read",
        "ثبت تأخیر خواندن و هشدار به بالادست بعدی",
        "shift.reminders",
        "read_late_after_minutes",
        1,
        "",
        "next_superior",
        None,
        True,
        False,
    ),
    (
        "handover_read",
        "هشدار به رئیس واحد: پیگیری نشد",
        "shift.reminders",
        "head_after_minutes",
        1,
        "",
        "head",
        None,
        False,
        False,
    ),
)


def forwards(apps: Any, schema_editor: Any) -> None:
    role = '"' + settings.DB_APP_ROLE.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cur:
        cur.execute(SQL_FILE.read_text(encoding="utf-8"))
        for table, using in POLICIES.items():
            cur.execute(enable_rls_sql(table, using))
        cur.execute("REVOKE ALL ON FUNCTION kh_can_see_handover(bigint, bigint) FROM PUBLIC")
        cur.execute(f"GRANT EXECUTE ON FUNCTION kh_can_see_handover(bigint, bigint) TO {role}")
    rule_model = apps.get_model("shift", "EscalationRule")
    for order, (kind, name, key, field, sign, priority, target, repeat, records, marks) in enumerate(
        DEFAULT_RULES
    ):
        rule_model.objects.create(
            kind=kind,
            name=name,
            setting_key=key,
            setting_field=field,
            offset_minutes=sign,  # with a setting_key only the sign is used (-1 = before the due time)
            priority=priority,
            target=target,
            repeat_minutes=repeat,
            records_delay=records,
            marks_delayed=marks,
            sort_order=order,
        )


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in POLICIES:
            cur.execute(disable_rls_sql(table))
        cur.execute("DROP FUNCTION IF EXISTS kh_can_see_handover(bigint, bigint)")


class Migration(migrations.Migration):
    dependencies = [("shift", "0001_initial"), ("work", "0002_rls")]

    operations = [migrations.RunPython(forwards, backwards)]
