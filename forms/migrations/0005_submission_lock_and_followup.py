"""Step 3.8: a signed (locked) submission can never change its content, and the follow-up ladder
for form approval steps (escalation kind "form_step_pending", times from escalation.approval)."""

from typing import Any

from django.db import migrations

LOCK_TRIGGER = """
CREATE OR REPLACE FUNCTION kh_submission_locked() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'submissions are never deleted';
    END IF;
    IF OLD.locked AND (
        NOT NEW.locked
        OR NEW.data IS DISTINCT FROM OLD.data
        OR NEW.form_version_id IS DISTINCT FROM OLD.form_version_id
        OR NEW.submitter_id IS DISTINCT FROM OLD.submitter_id
        OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
        OR NEW.signed_at IS DISTINCT FROM OLD.signed_at
        OR NEW.client_uuid IS DISTINCT FROM OLD.client_uuid
    ) THEN
        RAISE EXCEPTION 'a signed submission is locked';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS kh_submission_locked ON submissions;
CREATE TRIGGER kh_submission_locked BEFORE UPDATE OR DELETE ON submissions
    FOR EACH ROW EXECUTE FUNCTION kh_submission_locked();
CREATE OR REPLACE FUNCTION kh_signature_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'signatures are append-only';
END $$;
DROP TRIGGER IF EXISTS kh_signature_append_only ON signatures;
CREATE TRIGGER kh_signature_append_only BEFORE UPDATE OR DELETE ON signatures
    FOR EACH ROW EXECUTE FUNCTION kh_signature_append_only();
"""

RULES = (
    ("یادآوری تأیید فرم", "remind_minutes", "supervisor", False),
    ("هشدار به بالادست بعدی: تأیید فرم معطل", "next_superior_minutes", "next_superior", True),
)


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(LOCK_TRIGGER)
    rule = apps.get_model("shift", "EscalationRule")
    for order, (name, field, target, records) in enumerate(RULES):
        rule.objects.create(
            kind="form_step_pending",
            name=name,
            setting_key="escalation.approval",
            setting_field=field,
            offset_minutes=1,
            target=target,
            records_delay=records,
            sort_order=order,
        )


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute("DROP TRIGGER IF EXISTS kh_submission_locked ON submissions")
        cur.execute("DROP TRIGGER IF EXISTS kh_signature_append_only ON signatures")
    apps.get_model("shift", "EscalationRule").objects.filter(kind="form_step_pending").delete()


class Migration(migrations.Migration):
    dependencies = [("forms", "0004_rls_builder"), ("shift", "0003_duty_ack_rules")]

    operations = [migrations.RunPython(forwards, backwards)]
