"""Make an encrypted backup now (same as the nightly job)."""

from typing import Any

from django.core.management.base import BaseCommand

from core.backup import run_backup


class Command(BaseCommand):
    help = (
        "Dump the database (+ local media), encrypt it with BACKUP_ENCRYPTION_KEY and keep the newest copies."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        path = run_backup()
        self.stdout.write(self.style.SUCCESS(f"Backup written: {path}"))
