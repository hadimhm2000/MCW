"""Seed the SYSTEM permission data (codes + 8 templates). Factory data is not seeded here."""

from typing import Any

from django.db import migrations


def forwards(apps: Any, schema_editor: Any) -> None:
    from org.seed import seed_permissions

    seed_permissions(
        apps.get_model("org", "Permission"),
        apps.get_model("org", "PermissionTemplate"),
        apps.get_model("org", "TemplatePermission"),
    )


class Migration(migrations.Migration):
    dependencies = [("org", "0003_person_permission_overrides")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
