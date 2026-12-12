"""Row-Level Security: app role, grants, helper functions, policies and the append-only log.

The app connects as DB_APP_ROLE, which is NOT the owner of the tables, so policies apply.
Migrations run as the owner (DATABASE_OWNER_URL, see core/management/commands/migrate.py).
"""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import migrations

from core.rls import disable_rls_sql, enable_rls_sql

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "rls_0003.sql"

# Business tables: the app role may never DELETE rows (soft delete only).
NO_DELETE_TABLES = (
    "persons",
    "units",
    "positions",
    "person_positions",
    "position_duties",
    "duty_acks",
    "delegations",
    "position_changes",
    "shifts",
    "permissions",
    "permission_templates",
    "person_permission_overrides",
    "activity_events",
    "record_views",
    "files",
    "notifications",
    "sms_log",
    "credentials",
    "mfa_settings",
    "mfa_recovery_codes",
    "sessions",
    "login_notices",
    "invite_links",
    "invite_requests",
    "import_jobs",
    "import_rows",
    "bulk_operations",
    "holidays",
    "report_schedules",
)

PERSONS_USING = "kh_is_system() OR kh_can_see_person(kh_current_person(), id)"
POSITIONS_USING = "kh_is_system() OR kh_current_person() IS NOT NULL"
POSITIONS_WRITE = "kh_is_system() OR kh_has_perm(kh_current_person(), 'org.edit')"
ASSIGN_USING = "kh_is_system() OR kh_can_see_person(kh_current_person(), person_id)"
ASSIGN_WRITE = (
    "kh_is_system() OR kh_has_perm(kh_current_person(), 'org.edit') "
    "OR kh_has_perm(kh_current_person(), 'people.manage') OR kh_has_perm(kh_current_person(), 'bulk.assign')"
)


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def create_role(apps: Any, schema_editor: Any) -> None:
    role = settings.DB_APP_ROLE
    password = settings.DB_APP_PASSWORD
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        exists = cur.fetchone() is not None
        login = "LOGIN" if password else "NOLOGIN"
        if not exists:
            cur.execute(f"CREATE ROLE {_q(role)} {login} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
        else:
            cur.execute(f"ALTER ROLE {_q(role)} {login}")
        if password:
            cur.execute(f"ALTER ROLE {_q(role)} PASSWORD %s", [password])
        # Let the owner switch to the app role (tests use SET ROLE to prove RLS).
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        is_super = cur.fetchone()[0]
        if not is_super:
            cur.execute(f"GRANT {_q(role)} TO current_user")
        cur.execute("SELECT current_database()")
        db = cur.fetchone()[0]
        cur.execute(f"GRANT CONNECT ON DATABASE {_q(db)} TO {_q(role)}")
        cur.execute(f"GRANT USAGE ON SCHEMA public TO {_q(role)}")
        cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {_q(role)}")
        cur.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_q(role)}")
        cur.execute(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO {_q(role)}"
        )
        cur.execute(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {_q(role)}"
        )
        for table in NO_DELETE_TABLES:
            cur.execute(f"REVOKE DELETE ON {_q(table)} FROM {_q(role)}")
        cur.execute(f"REVOKE UPDATE ON activity_events FROM {_q(role)}")


def install_sql(apps: Any, schema_editor: Any) -> None:
    role = _q(settings.DB_APP_ROLE)
    with schema_editor.connection.cursor() as cur:
        cur.execute(SQL_FILE.read_text(encoding="utf-8"))
        cur.execute(enable_rls_sql("persons", PERSONS_USING))
        cur.execute(enable_rls_sql("positions", POSITIONS_USING, write_check=POSITIONS_WRITE))
        cur.execute(enable_rls_sql("person_positions", ASSIGN_USING, write_check=ASSIGN_WRITE))
        cur.execute(f"GRANT SELECT ON person_directory, position_directory TO {role}")
        cur.execute("REVOKE ALL ON FUNCTION kh_acting_positions(bigint) FROM PUBLIC")
        cur.execute(f"GRANT EXECUTE ON FUNCTION kh_acting_positions(bigint) TO {role}")


def uninstall_sql(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        for table in ("persons", "positions", "person_positions"):
            cur.execute(disable_rls_sql(table))
        cur.execute(
            """
            DROP TRIGGER IF EXISTS activity_events_append_only ON activity_events;
            DROP TRIGGER IF EXISTS activity_events_no_truncate ON activity_events;
            DROP FUNCTION IF EXISTS kh_block_change();
            DROP VIEW IF EXISTS person_directory;
            DROP VIEW IF EXISTS position_directory;
            DROP FUNCTION IF EXISTS kh_can_see_person(bigint, bigint);
            DROP FUNCTION IF EXISTS kh_has_perm(bigint, text);
            DROP FUNCTION IF EXISTS kh_person_scope(bigint);
            DROP FUNCTION IF EXISTS kh_acting_positions(bigint);
            DROP FUNCTION IF EXISTS kh_scope_rank(text);
            DROP FUNCTION IF EXISTS kh_is_system();
            DROP FUNCTION IF EXISTS kh_current_person();
            """
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_initial"),
        ("org", "0004_seed_permissions"),
        ("identity", "0002_initial"),
    ]
    operations = [
        migrations.RunPython(create_role, migrations.RunPython.noop),
        migrations.RunPython(install_sql, uninstall_sql),
    ]
