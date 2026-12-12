"""Decrypt a backup into a folder (db.dump for pg_restore, and media/ with local storage)."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.backup import BackupError, extract


class Command(BaseCommand):
    help = "Decrypt a .kbak backup into an empty folder for a manual restore (see docs_fa/windows_vps_deploy.md)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("file")
        parser.add_argument("folder")

    def handle(self, *args: Any, **options: Any) -> None:
        folder = Path(options["folder"])
        folder.mkdir(parents=True, exist_ok=True)
        if any(folder.iterdir()):
            raise CommandError("The target folder must be empty.")
        try:
            dump = extract(Path(options["file"]), folder)
        except BackupError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(f"Decrypted: {dump}"))
