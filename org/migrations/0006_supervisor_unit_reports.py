"""Supervisors see unit reports by default (owner's decision, phase 3 review).

Only adds the one link; any other change the admin made to the template is kept.
"""

from typing import Any

from django.db import migrations


def forwards(apps: Any, schema_editor: Any) -> None:
    template = apps.get_model("org", "PermissionTemplate").objects.filter(code="supervisor").first()
    perm = apps.get_model("org", "Permission").objects.filter(key="report.unit").first()
    if template is not None and perm is not None:
        apps.get_model("org", "TemplatePermission").objects.get_or_create(template=template, permission=perm)


class Migration(migrations.Migration):
    dependencies = [("org", "0005_shift_works_on_holidays")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
