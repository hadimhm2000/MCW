"""Transparent supervisor in RLS (step 3.2): the owner's direct upstream may READ a channel.
Writing stays with members (kh_can_write_channel is unchanged). There is no admin read path."""

from typing import Any

from django.db import migrations

READ_WITH_OBSERVER = """
CREATE OR REPLACE FUNCTION kh_can_read_channel(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_in_channel(ch) OR EXISTS (
        SELECT 1 FROM channels c
        WHERE c.id = ch AND kh_current_person() IS NOT NULL AND (
            c.observer_person_id = kh_current_person()
            OR (c.observer_position_id IS NOT NULL AND kh_acts_in(kh_current_person(), c.observer_position_id))))
$$;
"""

MEMBERS_ONLY = """
CREATE OR REPLACE FUNCTION kh_can_read_channel(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_in_channel(ch)
$$;
"""


def forwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(READ_WITH_OBSERVER)


def backwards(apps: Any, schema_editor: Any) -> None:
    with schema_editor.connection.cursor() as cur:
        cur.execute(MEMBERS_ONLY)


class Migration(migrations.Migration):
    dependencies = [("chat", "0003_channel_observer"), ("work", "0002_rls")]

    operations = [migrations.RunPython(forwards, backwards)]
