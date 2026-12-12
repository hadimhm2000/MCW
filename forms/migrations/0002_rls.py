"""RLS for forms, submissions and signatures. See forms/sql/rls_forms_0002.sql."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_forms_0002.sql"
ME = "kh_current_person()"
SYS = "kh_is_system()"
BUILD = f"kh_has_perm({ME}, 'forms.build')"

POLICIES: dict[str, tuple[str, str]] = {
    "form_categories": (f"{SYS} OR {ME} IS NOT NULL", f"{SYS} OR {BUILD}"),
    "forms": (f"{SYS} OR {BUILD} OR kh_can_use_form(id)", f"{SYS} OR {BUILD}"),
    "form_versions": (
        f"{SYS} OR {BUILD} OR kh_can_use_form(form_id)"
        " OR EXISTS (SELECT 1 FROM submissions s WHERE s.form_version_id = form_versions.id"
        " AND kh_can_see_submission(s.id))",
        f"{SYS} OR {BUILD}",
    ),
    "form_visibility": (f"{SYS} OR {BUILD} OR kh_can_use_form(form_id)", f"{SYS} OR {BUILD}"),
    "form_flows": (f"{SYS} OR {BUILD} OR kh_can_use_form(form_id)", f"{SYS} OR {BUILD}"),
    "form_favorites": (f"{SYS} OR person_id = {ME}", f"{SYS} OR person_id = {ME}"),
    "submissions": (f"{SYS} OR kh_can_see_submission(id)", f"{SYS} OR submitter_id = {ME}"),
    "submission_steps": (f"{SYS} OR kh_can_see_submission(submission_id)", f"{SYS}"),
    "signatures": (
        f"{SYS} OR person_id = {ME}"
        " OR (target_type = 'submission' AND kh_can_see_submission(target_id))"
        " OR (target_type = 'step' AND EXISTS (SELECT 1 FROM submission_steps st"
        " WHERE st.id = signatures.target_id AND kh_can_see_submission(st.submission_id)))",
        f"{SYS} OR person_id = {ME}",
    ),
}
FUNCTIONS = ("kh_form_visible_to(bigint, bigint)", "kh_can_use_form(bigint)", "kh_can_see_submission(bigint)")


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
    dependencies = [("forms", "0001_initial"), ("work", "0002_rls")]

    operations = [migrations.RunPython(forwards, backwards)]
