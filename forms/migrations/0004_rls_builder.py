"""Step 3.7: published form versions are immutable (DB trigger), unpublished drafts are visible only to
form builders, and form_imports gets RLS (builders only)."""

from typing import Any

from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

ME = "kh_current_person()"
SYS = "kh_is_system()"
BUILD = f"kh_has_perm({ME}, 'forms.build')"

VERSIONS_READ = (
    f"{SYS} OR {BUILD} OR (published_at IS NOT NULL AND kh_can_use_form(form_id))"
    " OR EXISTS (SELECT 1 FROM submissions s WHERE s.form_version_id = form_versions.id"
    " AND kh_can_see_submission(s.id))"
)
OLD_VERSIONS_READ = (
    f"{SYS} OR {BUILD} OR kh_can_use_form(form_id)"
    " OR EXISTS (SELECT 1 FROM submissions s WHERE s.form_version_id = form_versions.id"
    " AND kh_can_see_submission(s.id))"
)

TRIGGER = """
CREATE OR REPLACE FUNCTION kh_form_version_frozen() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'form_versions rows are never deleted';
    END IF;
    IF OLD.published_at IS NOT NULL THEN
        RAISE EXCEPTION 'a published form version cannot be changed';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS kh_form_version_frozen ON form_versions;
CREATE TRIGGER kh_form_version_frozen BEFORE UPDATE OR DELETE ON form_versions
    FOR EACH ROW EXECUTE FUNCTION kh_form_version_frozen();
"""


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(TRIGGER)
        cur.execute(enable_rls_sql("form_versions", VERSIONS_READ, write_check=f"{SYS} OR {BUILD}"))
        cur.execute(enable_rls_sql("form_imports", f"{SYS} OR {BUILD}"))


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute("DROP TRIGGER IF EXISTS kh_form_version_frozen ON form_versions")
        cur.execute(enable_rls_sql("form_versions", OLD_VERSIONS_READ, write_check=f"{SYS} OR {BUILD}"))
        cur.execute(disable_rls_sql("form_imports"))


class Migration(migrations.Migration):
    dependencies = [("forms", "0003_builder_import")]

    operations = [migrations.RunPython(forwards, backwards)]
