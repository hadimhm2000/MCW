"""Official print with letterhead (map 11.6).

- Only holders of `print.official` who may also see the document get the button; the views and the
  service refuse everybody else (an ordinary user always sees the form on screen, never the official PDF).
- request_print writes a print_logs row + activity event, then a Celery task renders the PDF with
  Playwright (headless Chromium, so Persian shaping is right) and stores it for the printer only.
- The PDF carries the letterhead, number, Jalali date, content, signatures, a small watermark
  (printer + time) and a QR to a public page that only says «معتبر است» with minimal info.
- Targets are pluggable: forms register "submission"; letters register "letter" (step 3.10).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from core.activity import log_event
from core.files import store_upload
from core.models import FileKind
from core.rls import system_context
from core.templatetags.fa import jdatetime_filter
from forms import letterheads
from forms.library import FormError
from forms.models import Letterhead, PrintLog, PrintStatus
from identity.mfa import qr_svg
from identity.models import Person
from org.access import can

logger = logging.getLogger(__name__)
NOT_ALLOWED = "چاپ رسمی فقط برای دارندگان اجازه «چاپ رسمی» است."


@dataclass
class Printable:
    """What a target gives the print template (already checked to be visible to the printer)."""

    title: str
    number: str
    date: Any
    unit_id: int | None
    person_name: str
    person_meta: str
    rows: list[dict[str, Any]]
    signatures: list[dict[str, Any]] = field(default_factory=list)
    content_hash: str = ""
    verify_label: str = ""  # one line shown on the public verification page


# loader(person, target_id) -> Printable | None (None = not visible / not printable)
TARGETS: dict[str, Callable[[Person, int], Printable | None]] = {}
# verifier(target_id) -> (still valid?, title, number, date)
VERIFIERS: dict[str, Callable[[int], tuple[bool, str, str, Any]]] = {}


def register_target(
    name: str,
    loader: Callable[[Person, int], Printable | None],
    verifier: Callable[[int], tuple[bool, str, str, Any]],
) -> None:
    TARGETS[name] = loader
    VERIFIERS[name] = verifier


def can_print(person: Person, target_type: str, target_id: int) -> bool:
    if not can(person, "print.official") or target_type not in TARGETS:
        return False
    return TARGETS[target_type](person, target_id) is not None


def new_token() -> str:
    return secrets.token_urlsafe(24)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def request_print(
    person: Person, target_type: str, target_id: int, *, base_url: str, letterhead_id: int | None = None
) -> PrintLog:
    if not can(person, "print.official"):
        raise FormError(NOT_ALLOWED)
    loader = TARGETS.get(target_type)
    doc = loader(person, target_id) if loader else None
    if doc is None:
        raise FormError("این سند برای چاپ رسمی در دسترس نیست.")
    with system_context():
        if letterhead_id:
            lh = Letterhead.objects.filter(pk=letterhead_id, active=True).first()
        else:
            lh = letterheads.for_unit(doc.unit_id)
    if lh is None:
        raise FormError(letterheads.NO_LETTERHEAD)
    token = new_token()
    now = timezone.now()
    with transaction.atomic():
        entry = PrintLog.objects.create(
            person=person,
            target_type=target_type,
            target_id=target_id,
            letterhead=lh,
            at=now,
            watermark_text=f"{person.full_name} · {jdatetime_filter(now)}"[:200],
            qr_token=_hash(token),
        )
        log_event(
            "print.requested",
            actor=person,
            obj=entry,
            after={"target": f"{target_type}:{target_id}", "letterhead": lh.pk},
        )
        verify_url = f"{(settings.SITE_URL or base_url).rstrip('/')}/v/{token}/"
        transaction.on_commit(lambda: _queue(entry.pk, verify_url))
    return entry


def _queue(log_id: int, verify_url: str) -> None:
    from forms.tasks import render_print

    render_print.delay(log_id, verify_url)


def _font_faces() -> str:
    out = []
    for weight, name in ((400, "Regular"), (700, "Bold")):
        path = Path(settings.BASE_DIR) / "static" / "fonts" / f"Vazirmatn-{name}.woff2"
        if path.exists():
            data = base64.b64encode(path.read_bytes()).decode()
            out.append(
                f"@font-face{{font-family:Vazirmatn;font-weight:{weight};"
                f"src:url(data:font/woff2;base64,{data}) format('woff2')}}"
            )
    return "".join(out)


def render_html(entry: PrintLog, verify_url: str) -> str:
    doc = TARGETS[entry.target_type](entry.person, entry.target_id)
    if doc is None:
        raise FormError("این سند دیگر در دسترس نیست.")
    lh = entry.letterhead
    return render_to_string(
        "forms/print.html",
        {
            "doc": doc,
            "lh": lh,
            "lh_fields": lh.fields,
            "logo": letterheads.logo_data_uri(lh),
            "design": letterheads.design_data_uri(lh) if lh.background_file_id else "",
            "qr": qr_svg(verify_url),
            "watermark": entry.watermark_text,
            "printed_at": entry.at,
            "fonts": _font_faces(),
        },
    )


# A Windows service (no desktop, LocalSystem) often has no usable GPU; Chromium then fails to start
# unless the GPU is off. The sandbox is already off by Playwright's default.
LAUNCH_ARGS = ["--disable-gpu", "--no-first-run", "--no-default-browser-check"]


def chromium_path() -> str | None:
    """PLAYWRIGHT_CHROMIUM when it points at a real file, else None (Playwright's own browser)."""
    path = (settings.PLAYWRIGHT_CHROMIUM or "").strip().strip('"')
    if path and not Path(path).is_file():
        logger.error("PLAYWRIGHT_CHROMIUM does not exist: %s; trying Playwright's own Chromium", path)
        return None
    return path or None


_LOOP_LOCK = threading.Lock()


@contextmanager
def _subprocess_capable_loop() -> Iterator[None]:
    """Playwright starts its driver as a subprocess, which on Windows needs the Proactor event loop.

    Daphne (imported with the Django apps) switches the whole process to the Selector policy,
    which cannot start subprocesses there (NotImplementedError). The policy only decides how
    new loops are made, so it is swapped back just while Playwright makes its own loop.
    """
    if sys.platform != "win32":
        yield
        return
    with _LOOP_LOCK:
        old = asyncio.get_event_loop_policy()
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]
        try:
            yield
        finally:
            asyncio.set_event_loop_policy(old)


def html_to_pdf(html: str) -> bytes:
    from playwright.sync_api import sync_playwright

    with _subprocess_capable_loop(), sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path(), headless=True, args=LAUNCH_ARGS)
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()


def render(entry: PrintLog, verify_url: str) -> PrintLog:
    """Celery task body (system context; the loader re-checks visibility as the printer)."""
    from core.rls import rls_context

    try:
        with rls_context(entry.person_id):  # the document is read with the printer's own visibility
            html = render_html(entry, verify_url)
        pdf = html_to_pdf(html)
    except Exception as exc:
        # the reason goes to the worker log (the document text is never in it); `manage.py print_selftest`
        # shows the same problem on the server
        logger.exception("Official print %s failed", entry.pk)
        with system_context():
            PrintLog.objects.filter(pk=entry.pk).update(status=PrintStatus.FAILED)
            log_event(
                "print.failed",
                obj=entry,
                after={
                    "error": type(exc).__name__,
                    "detail": str(exc).splitlines()[0][:200] if str(exc) else "",
                },
            )
            return PrintLog.objects.get(pk=entry.pk)
    with system_context():
        record = store_upload(
            owner=entry.person,
            data=pdf,
            kind=FileKind.DOC,
            purpose="official_print",
            original_name=f"print-{entry.pk}.pdf",
        )
        PrintLog.objects.filter(pk=entry.pk).update(status=PrintStatus.DONE, pdf_file=record)
        log_event("print.done", obj=entry, after={"file": record.pk})
    return PrintLog.objects.get(pk=entry.pk)


def record_download(person: Person, entry: PrintLog) -> None:
    with transaction.atomic():
        PrintLog.objects.filter(pk=entry.pk).update(downloads=entry.downloads + 1)
        log_event("print.downloaded", actor=person, obj=entry, after={"downloads": entry.downloads + 1})


def verify_token(token: str) -> dict[str, Any] | None:
    """Public QR page: only «معتبر است», the title, number and date. Nothing personal."""
    with system_context():
        entry = PrintLog.objects.filter(qr_token=_hash(token)).first()
        if entry is None or entry.target_type not in VERIFIERS:
            return None
        valid, title, number, when = VERIFIERS[entry.target_type](entry.target_id)
    return {"valid": valid, "title": title, "number": number, "date": when, "printed_at": entry.at}
