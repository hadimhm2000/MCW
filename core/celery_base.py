"""Celery base task: every task body runs in a transaction with an RLS context.

Call a task for a person with `task.delay(..., _rls_person_id=person.pk)`; without it the task
runs as the trusted system (scheduled jobs such as HR sync or retention cleanup).
"""

from __future__ import annotations

from typing import Any

from celery import Task

from core.rls import rls_context


class RlsTask(Task):  # type: ignore[type-arg]
    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        person_id = kwargs.pop("_rls_person_id", None)
        with rls_context(person_id, system=person_id is None):
            return super().__call__(*args, **kwargs)
