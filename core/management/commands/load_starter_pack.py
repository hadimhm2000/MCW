"""Load a starter pack: shows a preview first; applies only with --apply (idempotent)."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.configio import ConfigError, available_packs, load_starter_pack
from core.rls import rls_context


class Command(BaseCommand):
    help = "Preview or load a starter pack (folder in starter_packs/). Re-running never duplicates."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("name", nargs="?", help="Pack name, e.g. empty or tile_factory")
        parser.add_argument("--apply", action="store_true", help="Apply after the preview")
        parser.add_argument("--list", action="store_true", help="List available packs")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["list"] or not options["name"]:
            for name, title in available_packs():
                self.stdout.write(f"{name}\t{title}")
            return
        try:
            with rls_context(system=True):
                plan = load_starter_pack(options["name"], actor=None, apply=False)
                for line in plan.errors:
                    self.stderr.write(f"ERROR {line}")
                if not plan.ok:
                    raise CommandError("The pack is invalid; nothing was applied.")
                self.stdout.write(f"Preview: {plan.summary()}")
                for line in plan.create:
                    self.stdout.write(f"+ {line}")
                if options["apply"]:
                    result = load_starter_pack(options["name"], actor=None, apply=True)
                    self.stdout.write(self.style.SUCCESS(f"Applied: {result.summary()}"))
                else:
                    self.stdout.write("Nothing applied. Run again with --apply to load it.")
        except ConfigError as exc:
            raise CommandError(str(exc)) from exc
