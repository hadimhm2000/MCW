"""Copy new field options of a starter pack (min_today, days_between) into forms already installed.

Published versions are frozen, so each changed form gets a new published version (same fields, only
the options added). Shows a preview first; changes nothing without --apply. Re-running is harmless.
"""

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from core.activity import log_event
from core.configio import packs_dir
from core.rls import rls_context
from forms.builder import _next_no, validate_schema
from forms.models import Form, FormStatus, FormVersion

OPTIONS = ("min_today", "days_between")


def _options(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out = {}
    for step in schema.get("steps", []):
        for field in step.get("fields", []):
            wanted = {k: field[k] for k in OPTIONS if k in field}
            if wanted:
                out[field["key"]] = wanted
    return out


def _merged(schema: dict[str, Any], options: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The schema with the options added, or None when nothing would change."""
    changed = False
    steps = []
    for step in schema.get("steps", []):
        fields = []
        for field in step.get("fields", []):
            extra = {k: v for k, v in options.get(field["key"], {}).items() if field.get(k) != v}
            if extra:
                field = {**field, **extra}
                changed = True
            fields.append(field)
        steps.append({**step, "fields": fields})
    return {"steps": steps} if changed else None


class Command(BaseCommand):
    help = "Add a starter pack's new field options to the installed forms of the same title."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("name", help="Pack name, e.g. tile_factory")
        parser.add_argument("--apply", action="store_true", help="Apply after the preview")

    def handle(self, *args: Any, **options: Any) -> None:
        pack_file = packs_dir() / options["name"] / "pack.json"
        if not pack_file.is_file():
            raise CommandError("Pack not found.")
        pack_forms = json.loads(pack_file.read_text(encoding="utf-8")).get("forms", [])
        with rls_context(system=True):
            for item in pack_forms:
                wanted = _options(item.get("schema", {}))
                form = Form.objects.filter(title=item.get("title"), current_version__isnull=False).first()
                if not wanted or form is None or form.current_version is None:
                    continue
                schema = _merged(dict(form.current_version.schema), wanted)
                if schema is None:
                    continue
                self.stdout.write(f"~ form {form.pk}: {', '.join(sorted(wanted))}")
                if options["apply"]:
                    self._publish(form, schema)
        if not options["apply"]:
            self.stdout.write("Nothing applied. Run again with --apply.")

    def _publish(self, form: Form, raw: dict[str, Any]) -> None:
        schema = validate_schema(raw)
        with transaction.atomic():
            form = Form.objects.select_for_update().get(pk=form.pk)
            if form.versions.filter(published_at__isnull=True).exists():
                self.stderr.write(f"! form {form.pk} has an open draft in the builder; skipped")
                return
            before = {"version": form.current_version_id}
            version = FormVersion.objects.create(
                form=form, version_no=_next_no(form), schema=schema, published_at=timezone.now()
            )
            form.current_version = version
            form.status = FormStatus.PUBLISHED
            form.save(update_fields=["current_version", "status", "updated_at"])
            log_event(
                "form.published",
                actor=None,
                obj=form,
                before=before,
                after={"version_no": version.version_no, "pack_options": True},
            )
        self.stdout.write(self.style.SUCCESS(f"  published version {version.version_no}"))
