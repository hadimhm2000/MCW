"""Row-Level Security helpers.

The database decides what a person may see. Each request (and each Celery task) runs in a
transaction where `app.person_id` (or `app.system`) is set with SET LOCAL semantics, and the
policies call SQL functions defined in migration core 0003.

To protect a future table, add a migration operation:

    from core.rls import EnableRls
    operations = [EnableRls("letters", using="kh_is_system() OR kh_can_see_person(kh_current_person(), owner_id)")]
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from django.db import connection, migrations, transaction


def enable_rls_sql(table: str, using: str, *, write_check: str | None = None) -> str:
    """SQL that enables RLS on `table` with a read policy and (optionally) a stricter write policy."""
    write = write_check or using
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kh_select ON {table};
DROP POLICY IF EXISTS kh_insert ON {table};
DROP POLICY IF EXISTS kh_update ON {table};
CREATE POLICY kh_select ON {table} FOR SELECT USING ({using});
CREATE POLICY kh_insert ON {table} FOR INSERT WITH CHECK ({write});
CREATE POLICY kh_update ON {table} FOR UPDATE USING ({using}) WITH CHECK ({write});
"""


def disable_rls_sql(table: str) -> str:
    return f"""
DROP POLICY IF EXISTS kh_select ON {table};
DROP POLICY IF EXISTS kh_insert ON {table};
DROP POLICY IF EXISTS kh_update ON {table};
ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
"""


def EnableRls(table: str, using: str, *, write_check: str | None = None) -> migrations.RunSQL:  # noqa: N802
    """Migration operation registering RLS for a table (helper for future tables)."""
    return migrations.RunSQL(enable_rls_sql(table, using, write_check=write_check), disable_rls_sql(table))


def _set(name: str, value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config(%s, %s, true)", [name, value])


def set_person(person_id: int | None) -> None:
    """Set the current person for the rest of the current transaction (like SET LOCAL)."""
    if not connection.in_atomic_block:
        raise RuntimeError("RLS context must be set inside a transaction.")
    _set("app.person_id", "" if person_id is None else str(int(person_id)))


@contextmanager
def rls_context(person_id: int | None = None, *, system: bool = False) -> Iterator[None]:
    """Open a transaction whose queries run as `person_id` (or as the trusted system)."""
    with transaction.atomic():
        set_person(person_id)
        _set("app.system", "on" if system else "off")
        yield


@contextmanager
def system_context() -> Iterator[None]:
    """Temporarily act as the trusted system inside the current transaction (login, imports).

    Only server code that has already checked permissions may use this.
    """
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('app.system', true)")
            row = cursor.fetchone()
        previous = (row[0] if row else "") or "off"
        _set("app.system", "on")
        try:
            yield
        finally:
            # After a failed query the savepoint rollback restores the setting itself;
            # querying now would hide the real error behind TransactionManagementError.
            if not connection.needs_rollback:
                _set("app.system", previous)


def trusted_read[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Run a read-only routing/directory lookup as the trusted system.

    The persons policy hides people outside the viewer's scope, but workflow code must
    still find who approves, who responds and who a task came from. Use this only on
    functions that never return data beyond names and posts of those people.
    """

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with system_context():
            return func(*args, **kwargs)

    return wrapper


def current_person_id() -> int | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT kh_current_person()")
        row: Any = cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else None
