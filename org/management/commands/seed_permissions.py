"""Create or update the permission codes and the 8 system templates."""

from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from org.seed import seed_permissions


class Command(BaseCommand):
    help = "Seed permission codes and the 8 system permission templates (idempotent)."

    def handle(self, *args: Any, **options: Any) -> None:
        with transaction.atomic():
            seed_permissions()
        self.stdout.write("Permissions and system templates are up to date.")
