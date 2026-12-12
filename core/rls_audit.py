"""RLS audit (step 3.12): which public tables lack Row-Level Security, and the reviewed reason for each.

A table is fine when RLS is enabled and it has policies. Tables without RLS must appear in
ALLOWED with the reason they are safe; anything else fails the audit (and CI).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db import connection

# Reference and configuration data that every signed-in person may read (no personal data),
# framework tables, and service-only tables that the app reads only through trusted services.
ALLOWED: dict[str, str] = {
    # framework
    "django_migrations": "framework metadata",
    "django_content_type": "framework metadata",
    "django_session": "unused by the app (own login sessions table); empty",
    "auth_group": "unused Django auth; empty",
    "auth_group_permissions": "unused Django auth; empty",
    "auth_permission": "framework metadata",
    "auth_user": "unused Django auth; empty",
    "auth_user_groups": "unused Django auth; empty",
    "auth_user_user_permissions": "unused Django auth; empty",
    # configuration and reference data (no personal data, editable only through audited admin services)
    "units": "org units are shown to everyone (org tree)",
    "shifts": "shift definitions are public within the factory",
    "permissions": "catalogue of permission codes",
    "permission_templates": "catalogue of access templates",
    "template_permissions": "catalogue of access templates",
    "position_paths": "closure table of the org tree (ids only)",
    "position_duties": "duty texts of posts, shown on the duties page",
    "position_changes": "org-tree change history, written by audited services",
    "request_types": "request type configuration",
    "settings": "factory settings (no secrets)",
    "holidays": "calendar",
    "escalation_rules": "escalation ladder configuration",
    "hr_api_sources": "service-only: read by the HR sync job; API keys are encrypted",
    "import_mapping_profiles": "service-only: column mappings of HR imports",
    # service-only security tables: never exposed by a view, read with the person's own id only
    "credentials": "service-only: PIN hashes, read by the login service for the typed code",
    "sessions": "service-only: hashed session keys",
    "mfa_settings": "service-only: TOTP secrets are encrypted",
    "mfa_challenges": "service-only: hashed codes",
    "mfa_recovery_codes": "service-only: hashed codes",
    "login_notices": "service-only: login alerts",
    "invite_links": "service-only: token hashes",
    "invite_requests": "service-only: admin approval queue",
    "sms_log": "service-only: no message text is stored",
    "files": "service-only: every download passes core.files.can_read_file and a short signed URL",
    "attachments": "service-only: links of files to records; reads check the record first",
    "bulk_operations": "service-only: admin bulk changes with undo",
    "delegations": "service-only: acting-for rows, read by routing",
    "import_jobs": "service-only: HR import previews (admin only)",
    "import_rows": "service-only: HR import previews (admin only)",
    "escalation_log": "service-only: escalation engine bookkeeping",
    "person_permission_overrides": "service-only: read by org.access for the person themself",
    "activity_events": (
        "append-only audit chain; the writer must read the last hash, so a person policy would break it. "
        "UPDATE/DELETE/TRUNCATE are blocked by triggers; reports read it through services only"
    ),
}


@dataclass
class AuditResult:
    protected: list[str] = field(default_factory=list)
    allowed: list[tuple[str, str]] = field(default_factory=list)
    failing: list[str] = field(default_factory=list)


def audit() -> AuditResult:
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT c.relname, c.relrowsecurity,
                   (SELECT count(*) FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = c.relname)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
            ORDER BY c.relname
            """
        )
        rows = cur.fetchall()
    result = AuditResult()
    for name, enabled, policies in rows:
        if enabled and policies:
            result.protected.append(name)
        elif name in ALLOWED:
            result.allowed.append((name, ALLOWED[name]))
        else:
            result.failing.append(name)
    return result
