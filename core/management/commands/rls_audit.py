"""List public tables without Row-Level Security and say why each one is (or is not) acceptable."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.rls_audit import audit


class Command(BaseCommand):
    help = "RLS audit: every table must have RLS with policies, or be on the reviewed allow-list."

    def handle(self, *args: Any, **options: Any) -> None:
        result = audit()
        for row in result.protected:
            self.stdout.write(f"OK    {row}")
        for table, reason in result.allowed:
            self.stdout.write(f"ALLOW {table}: {reason}")
        for table in result.failing:
            self.stdout.write(self.style.ERROR(f"FAIL  {table}: no RLS and not reviewed"))
        if result.failing:
            raise CommandError(f"{len(result.failing)} table(s) without RLS need a decision")
        self.stdout.write(self.style.SUCCESS(f"RLS audit passed ({len(result.protected)} protected tables)."))
