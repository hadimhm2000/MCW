"""Restore the newest (or a given) backup into a scratch database and compare row counts."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.backup import restore_test


class Command(BaseCommand):
    help = "Real restore test: restores a backup into <db>_restore_check, compares counts, drops it."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--file", default="", help="backup file (default: the newest)")

    def handle(self, *args: Any, **options: Any) -> None:
        report = restore_test(Path(options["file"]) if options["file"] else None)
        for table, (live, restored) in report.checks.items():
            self.stdout.write(f"{table}: live={live} restored={restored}")
        if not report.ok:
            raise CommandError(
                f"Restore test FAILED ({report.backup}): {report.error or 'counts do not match'}"
            )
        self.stdout.write(self.style.SUCCESS(f"Restore test passed: {report.backup}"))
