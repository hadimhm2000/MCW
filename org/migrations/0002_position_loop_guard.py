"""DB-level protection against loops in the position tree (second line of defence)."""

from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION kh_positions_no_loop() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    hit boolean;
BEGIN
    IF NEW.parent_position_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF NEW.parent_position_id = NEW.id THEN
        RAISE EXCEPTION 'position % cannot be its own parent', NEW.id USING ERRCODE = 'check_violation';
    END IF;
    WITH RECURSIVE up(id, parent_id, n) AS (
        SELECT p.id, p.parent_position_id, 1 FROM positions p WHERE p.id = NEW.parent_position_id
        UNION ALL
        SELECT p.id, p.parent_position_id, up.n + 1
        FROM positions p JOIN up ON p.id = up.parent_id
        WHERE up.n < 10000
    )
    SELECT EXISTS (SELECT 1 FROM up WHERE up.id = NEW.id) INTO hit;
    IF hit THEN
        RAISE EXCEPTION 'loop in position tree at position %', NEW.id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER positions_no_loop
BEFORE INSERT OR UPDATE OF parent_position_id ON positions
FOR EACH ROW EXECUTE FUNCTION kh_positions_no_loop();
"""

REVERSE = """
DROP TRIGGER IF EXISTS positions_no_loop ON positions;
DROP FUNCTION IF EXISTS kh_positions_no_loop();
"""


class Migration(migrations.Migration):
    dependencies = [("org", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
