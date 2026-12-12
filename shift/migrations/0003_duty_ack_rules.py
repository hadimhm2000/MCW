"""Follow-up rules for duties without «دیدم» (section 8.1). Times come from settings `escalation.duty`."""

from typing import Any

from django.db import migrations

RULES = (
    ("یادآوری «دیدم» وظیفه", "remind_minutes", "self", False),
    ("گزارش به سرپرست: وظیفه بدون «دیدم»", "supervisor_minutes", "supervisor", True),
)


def forwards(apps: Any, schema_editor: Any) -> None:
    rule_model = apps.get_model("shift", "EscalationRule")
    for order, (name, field, target, records) in enumerate(RULES, start=1):
        rule_model.objects.get_or_create(
            kind="duty_ack",
            setting_key="escalation.duty",
            setting_field=field,
            defaults={
                "name": name,
                "offset_minutes": 1,
                "target": target,
                "records_delay": records,
                "sort_order": order,
            },
        )


def backwards(apps: Any, schema_editor: Any) -> None:
    apps.get_model("shift", "EscalationRule").objects.filter(kind="duty_ack").update(active=False)


class Migration(migrations.Migration):
    dependencies = [("shift", "0002_rls_and_rules")]

    operations = [migrations.RunPython(forwards, backwards)]
