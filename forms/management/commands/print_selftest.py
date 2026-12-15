"""Check official printing on this server: Chromium path, Playwright version and a real test PDF.

Run it where the worker runs (same .env). It prints the exact error when a PDF cannot be built.
"""

import sys
import traceback
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand

from forms.printing import chromium_path, html_to_pdf

SAMPLE = """<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"></head>
<body><h1>آزمون چاپ MCW</h1><p>اگر این صفحه PDF شد، چاپ رسمی کار می‌کند.</p></body></html>"""


class Command(BaseCommand):
    help = "Build one test PDF with the configured Chromium and show the exact error if it fails."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--out", default="", help="Also save the test PDF to this path")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            pw = version("playwright")
        except PackageNotFoundError:
            pw = "NOT INSTALLED"
        configured = settings.PLAYWRIGHT_CHROMIUM or "(empty: Playwright's own Chromium)"
        self.stdout.write(f"python      : {sys.version.split()[0]}")
        self.stdout.write(f"playwright  : {pw}")
        self.stdout.write(f"PLAYWRIGHT_CHROMIUM: {configured}")
        if settings.PLAYWRIGHT_CHROMIUM:
            self.stdout.write(f"  exists    : {Path(settings.PLAYWRIGHT_CHROMIUM.strip().strip(chr(34))).is_file()}")
        self.stdout.write(f"  used      : {chromium_path() or '(Playwright default)'}")
        try:
            pdf = html_to_pdf(SAMPLE)
        except Exception:  # noqa: BLE001 - this command exists to show any error
            self.stderr.write(self.style.ERROR("FAILED to build a PDF:"))
            self.stderr.write(traceback.format_exc())
            sys.exit(1)
        if options["out"]:
            Path(options["out"]).write_bytes(pdf)
        self.stdout.write(self.style.SUCCESS(f"OK: test PDF built ({len(pdf)} bytes)."))
