"""File service (section 11): validate by magic bytes, clean images, store, sign download URLs.

- The type is detected from the file content, never from the name or the browser's header.
- Size limits, image size/quality, URL lifetime and retention come from the `settings` table.
- Photos are re-encoded from pixels only, which drops EXIF/GPS and any hidden payload.
- A virus-scan hook (`FILE_SCANNER` setting, dotted path) is called before storing.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess  # nosec: used only with a fixed ffprobe argument list
import tempfile
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import filetype
from django.conf import settings
from django.core import signing
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from PIL import Image, ImageOps, UnidentifiedImageError

from core.activity import log_event
from core.config import get_int, get_setting
from core.models import FileKind, ScanStatus, StoredFile

if TYPE_CHECKING:
    from identity.models import Person

IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

ALLOWED_MIMES: dict[str, set[str]] = {
    FileKind.PHOTO: IMAGE_MIMES,
    FileKind.VIDEO: {"video/mp4", "video/webm", "video/quicktime"},
    FileKind.VOICE: {"audio/ogg", "audio/mpeg", "audio/mp4", "audio/x-wav", "audio/webm", "video/webm"},
    FileKind.DOC: {"application/pdf", XLSX, DOCX, *IMAGE_MIMES},
    FileKind.SIGNATURE: {"image/png"},
    FileKind.LOGO: {"image/png", "image/jpeg", "image/webp"},
    FileKind.PDF_SOURCE: {"application/pdf", *IMAGE_MIMES},  # blank form to import (PDF or photo)
}
EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/x-wav": "wav",
    "audio/webm": "weba",
    "application/pdf": "pdf",
    XLSX: "xlsx",
    DOCX: "docx",
}
TIMED_KINDS = {FileKind.VIDEO, FileKind.VOICE}
# Purposes whose files every logged-in colleague may open (e.g. the profile photo).
PUBLIC_PURPOSES = {"profile_photo", "logo"}
# Blank forms uploaded to the form builder and their page previews: form builders only.
BUILDER_PURPOSES = {"form_source", "form_preview"}


class FileRejectedError(ValueError):
    """The upload was refused. The message is safe to show (Persian)."""


class VirusScanner(Protocol):
    def scan(self, data: bytes, mime: str) -> str:
        """Return a ScanStatus value: 'clean', 'infected' or 'skipped'."""


class NoScanner:
    """Default hook: no scanner configured. Plug a real one with the FILE_SCANNER setting."""

    def scan(self, data: bytes, mime: str) -> str:
        return ScanStatus.SKIPPED


def get_scanner() -> VirusScanner:
    path = getattr(settings, "FILE_SCANNER", "")
    scanner: VirusScanner = import_string(path)() if path else NoScanner()
    return scanner


def detect_mime(data: bytes) -> str | None:
    kind = filetype.guess(data[:8192])
    if kind is None:
        return None
    mime = str(kind.mime)
    if mime == "video/webm" and b"\x83\x81\x02" not in data[:4096]:
        return "video/webm"
    return mime


def _limits(kind: str) -> dict[str, Any]:
    limits = get_setting("media.limits")
    value = limits.get(kind, {}) if isinstance(limits, dict) else {}
    return value if isinstance(value, dict) else {}


def clean_image(data: bytes, mime: str, *, keep_alpha: bool) -> tuple[bytes, str]:
    """Re-encode an image from pixels only: no EXIF, no GPS, no trailing data; resized."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as opened:
            img: Image.Image = ImageOps.exif_transpose(opened) or opened
            max_px = get_int("files.image_max_px")
            img.thumbnail((max_px, max_px))
            out = io.BytesIO()
            if keep_alpha or mime == "image/png":
                clean = Image.new("RGBA", img.size)
                clean.paste(img.convert("RGBA"))
                clean.save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png"
            clean = Image.new("RGB", img.size)
            clean.paste(img.convert("RGB"))
            clean.save(out, format="JPEG", quality=get_int("files.image_quality"), optimize=True)
            return out.getvalue(), "image/jpeg"
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise FileRejectedError("تصویر معتبر نیست.") from None


def probe_duration(data: bytes) -> int | None:
    """Media length in seconds via ffprobe, if installed (None when it cannot be measured).

    The bytes go to a file in a temporary folder and the file is closed before ffprobe opens it:
    Windows refuses a second open of a NamedTemporaryFile. A phone's recorder (MediaRecorder WebM)
    writes no duration in the header; then the stream is decoded once and the last timestamp is used.
    """
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "media"
        path.write_bytes(data)
        result = subprocess.run(  # noqa: S603
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", str(path)],
            capture_output=True,
            timeout=20,
            check=False,
        )
        try:
            fmt = json.loads(result.stdout)["format"]
        except (ValueError, KeyError, TypeError):
            return None  # not a media file ffprobe understands
        try:
            return round(float(fmt["duration"]))
        except (ValueError, KeyError, TypeError):
            return _decoded_seconds(path)


TIME_RE = re.compile(rb"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _decoded_seconds(path: Path) -> int | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [ffmpeg, "-nostdin", "-v", "info", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        timeout=60,
        check=False,
    )
    found = TIME_RE.findall(result.stderr)
    if result.returncode != 0 or not found:
        return None
    h, m, s = found[-1]
    return round(int(h) * 3600 + int(m) * 60 + float(s))


@dataclass(frozen=True)
class CheckedFile:
    data: bytes
    mime: str
    duration_sec: int | None


def check_upload(data: bytes, kind: str) -> CheckedFile:
    """Validate type (magic bytes) and size; clean images. Raises FileRejectedError."""
    if kind not in ALLOWED_MIMES:
        raise FileRejectedError("نوع فایل نامعتبر است.")
    limits = _limits(kind)
    max_bytes = int(limits.get("max_mb", 10)) * 1024 * 1024
    if not data:
        raise FileRejectedError("فایل خالی است.")
    if len(data) > max_bytes:
        raise FileRejectedError(f"حجم فایل بیشتر از {limits.get('max_mb', 10)} مگابایت است.")
    mime = detect_mime(data)
    if mime is None or mime not in ALLOWED_MIMES[kind]:
        raise FileRejectedError("این نوع فایل پذیرفته نمی‌شود.")
    duration = None
    if mime in IMAGE_MIMES:
        data, mime = clean_image(data, mime, keep_alpha=kind in {FileKind.SIGNATURE, FileKind.LOGO})
    elif kind in TIMED_KINDS:
        duration = probe_duration(data)
        max_seconds = limits.get("max_seconds")
        if max_seconds and duration is not None and duration > int(max_seconds):
            raise FileRejectedError(f"طول فایل بیشتر از {max_seconds} ثانیه است.")
    return CheckedFile(data, mime, duration)


def _retention(kind: str) -> Any:
    days = get_setting("retention.media_days")
    if isinstance(days, dict) and kind in days:
        return timezone.now() + timedelta(days=int(days[kind]))
    return None


@transaction.atomic
def store_upload(
    *, owner: Person | None, data: bytes, kind: str, purpose: str = "", original_name: str = ""
) -> StoredFile:
    """Validate, scan and store a file, then create its record and an audit event."""
    checked = check_upload(data, kind)
    status = get_scanner().scan(checked.data, checked.mime)
    if status == ScanStatus.INFECTED:
        raise FileRejectedError("فایل آلوده تشخیص داده شد.")
    now = timezone.now()
    name = f"files/{now:%Y/%m}/{uuid.uuid4().hex}.{EXTENSIONS.get(checked.mime, 'bin')}"
    stored_name = default_storage.save(name, ContentFile(checked.data))
    record = StoredFile.objects.create(
        owner=owner,
        kind=kind,
        purpose=purpose,
        mime=checked.mime,
        size_bytes=len(checked.data),
        duration_sec=checked.duration_sec,
        storage_path=stored_name,
        sha256=hashlib.sha256(checked.data).hexdigest(),
        original_name=original_name[:255],
        scanned_at=now if status != ScanStatus.SKIPPED else None,
        scan_status=status,
        expires_at=_retention(kind),
    )
    log_event(
        "file.uploaded",
        actor=owner,
        obj=record,
        after={"kind": kind, "purpose": purpose, "mime": checked.mime, "size": len(checked.data)},
    )
    return record


def can_read_file(person: Person | None, record: StoredFile) -> bool:
    if person is None or not person.is_active or record.deleted_at is not None:
        return False
    if record.owner_id == person.pk or record.purpose in PUBLIC_PURPOSES:
        return True
    if record.purpose in BUILDER_PURPOSES:
        from org.access import can

        return can(person, "forms.build")
    if record.owner_id is not None:
        from identity.models import Person
        from org.visibility import can_see_person

        # Row-level security hides owners outside the viewer's scope: a hidden owner is "not visible".
        owner = Person.objects.filter(pk=record.owner_id).first()
        if owner is not None and can_see_person(person, owner):
            return True
    return _attached_to_visible_work(person, record)


def _attached_to_visible_work(person: Person, record: StoredFile) -> bool:
    """Media of a request/task is readable by everyone who may see that request/task (RLS helpers)."""
    from django.db import connection

    from work.models import Attachment

    checks = {"work.request": "kh_can_see_request", "work.task": "kh_can_see_task"}
    for owner_type, owner_id in Attachment.objects.filter(file=record).values_list("owner_type", "owner_id"):
        function = checks.get(owner_type)
        if function is None:
            continue
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {function}(%s, %s)", [person.pk, owner_id])
            row = cursor.fetchone()
        if row and row[0]:
            return True
    from shift.handover import can_see
    from shift.models import HandoverItem

    if _in_readable_chat(person, record):
        return True
    from forms.access import can_read_form_file

    if can_read_form_file(person, record):
        return True
    from letters.access import can_read_letter_file

    if can_read_letter_file(person, record):
        return True
    return any(
        can_see(person, item.handover)
        for item in HandoverItem.objects.filter(voice_file=record).select_related("handover")
    )


def _in_readable_chat(person: Person, record: StoredFile) -> bool:
    """Chat media: readable by everyone who may read the message's room (members, transparent supervisor)."""
    from chat import services
    from chat.models import MessageFile

    for mf in MessageFile.objects.filter(file=record).select_related("message"):
        try:
            services.get_room(person, mf.message.room)
        except services.ChatError:
            continue
        return True
    return False


_SIGNER_SALT = "karghahyar.files.download"


def signed_url(record: StoredFile) -> str:
    """Short-lived download URL. MinIO: presigned S3 URL; local disk: our signed link."""
    seconds = get_int("files.signed_url_seconds")
    if getattr(settings, "FILE_STORAGE", "local") == "minio":
        return str(default_storage.url(record.storage_path, expire=seconds))  # type: ignore[call-arg]
    token = signing.TimestampSigner(salt=_SIGNER_SALT).sign(str(record.pk))
    return reverse("file_signed_download", args=[token])


def unsign_token(token: str) -> int:
    """Return the file id of a valid, unexpired token. Raises signing.BadSignature (or SignatureExpired)."""
    value = signing.TimestampSigner(salt=_SIGNER_SALT).unsign(
        token, max_age=get_int("files.signed_url_seconds")
    )
    return int(value)


@transaction.atomic
def purge_expired(now: Any = None) -> int:
    """Retention: remove the bytes of expired files and mark their records deleted."""
    now = now or timezone.now()
    count = 0
    for record in StoredFile.objects.select_for_update().filter(expires_at__lte=now, deleted_at__isnull=True):
        default_storage.delete(record.storage_path)
        record.deleted_at = now
        record.save(update_fields=["deleted_at", "updated_at"])
        log_event("file.expired", obj=record)
        count += 1
    return count
