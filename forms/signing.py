"""Signature helpers (map 11.5): PIN re-check, drawn-signature check and the content fingerprint.

- The PIN is checked against the login credential with the same lockout counter as the login,
  so the signature popup cannot be used to guess a PIN. The PIN is never logged.
- A drawn signature must have enough "ink" and width; empty or very short ones are refused.
- content_hash = SHA-256 of a canonical JSON of what was signed (form, version, signer, answers),
  so any later change of the content is detectable.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from datetime import timedelta
from typing import Any

from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from core.activity import log_event
from core.config import get_int
from core.files import store_upload
from core.models import FileKind, StoredFile
from core.rls import system_context
from forms.library import FormError
from forms.models import Signature
from identity.models import Credential, Person
from identity.pins import verify_pin

EMPTY_SIGNATURE = "امضا خالی یا خیلی کوتاه است؛ دوباره امضا کنید."
WRONG_PIN = "رمز (PIN) درست نیست."
LOCKED_PIN = "به‌خاطر چند تلاش نادرست، رمز موقتاً قفل شده است. چند دقیقه بعد دوباره امتحان کنید."
MAX_SIGNATURE_BYTES = 512 * 1024


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def content_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(payload)).hexdigest()


def confirm_pin(person: Person, pin: str) -> None:
    """Raise FormError unless `pin` is the person's login PIN. Counts failures like the login."""
    now = timezone.now()
    with system_context():
        cred = Credential.objects.select_for_update().filter(person=person).first()
        if cred is None:
            raise FormError(WRONG_PIN)
        if cred.locked_until and cred.locked_until > now:
            raise FormError(LOCKED_PIN)
        if verify_pin(cred.pin_hash, pin or ""):
            if cred.failed_count:
                cred.failed_count = 0
                cred.save(update_fields=["failed_count", "updated_at"])
            return
        cred.failed_count += 1
        locked = cred.failed_count >= get_int("login.max_failed")
        if locked:
            cred.locked_until = now + timedelta(minutes=get_int("login.lock_minutes"))
            cred.failed_count = 0
        cred.save(update_fields=["failed_count", "locked_until", "updated_at"])
        log_event("signature.pin_failed", actor=person, obj=person, after={"locked": locked})
    raise FormError(LOCKED_PIN if locked else WRONG_PIN)


def decode_data_url(value: str) -> bytes:
    """'data:image/png;base64,...' from the canvas -> PNG bytes."""
    head, _, body = (value or "").partition(",")
    if head != "data:image/png;base64" or not body:
        raise FormError(EMPTY_SIGNATURE)
    try:
        data = base64.b64decode(body, validate=True)
    except ValueError as exc:
        raise FormError(EMPTY_SIGNATURE) from exc
    if len(data) > MAX_SIGNATURE_BYTES:
        raise FormError("تصویر امضا بیش از اندازه بزرگ است.")
    return data


def check_ink(png: bytes) -> None:
    """Refuse empty or very short signatures (thresholds in settings)."""
    try:
        with Image.open(io.BytesIO(png)) as img:
            rgba = img.convert("RGBA")
    except (UnidentifiedImageError, OSError) as exc:
        raise FormError(EMPTY_SIGNATURE) from exc
    width = rgba.width
    # ink = visible and dark (works for a transparent or a white background)
    mask = Image.eval(rgba.getchannel("A"), lambda a: 255 if a > 32 else 0)
    gray = Image.eval(rgba.convert("L"), lambda v: 255 if v < 160 else 0)
    ink = Image.composite(gray, Image.new("L", rgba.size, 0), mask)
    count = int(sum(ink.histogram()[1:]))  # every non-zero pixel is ink
    box = ink.getbbox()
    min_px = get_int("forms.signature_min_ink_px")
    min_width = width * get_int("forms.signature_min_width_pct") / 100
    if box is None or count < min_px or (box[2] - box[0]) < min_width:
        raise FormError(EMPTY_SIGNATURE)


def check_image(image: str) -> None:
    check_ink(decode_data_url(image))


def store_signature(
    person: Person, target_type: str, target_id: int, image: str, device: str, digest: str
) -> Signature:
    """Validate the drawn image and append a signature row (the caller has checked the PIN)."""
    png = decode_data_url(image)
    check_ink(png)
    record: StoredFile = store_upload(
        owner=person, data=png, kind=FileKind.SIGNATURE, purpose="signature", original_name="signature.png"
    )
    sig = Signature.objects.create(
        person=person,
        target_type=target_type,
        target_id=target_id,
        image_file=record,
        device=(device or "")[:200],
        content_hash=digest,
        pin_verified=True,
    )
    log_event(
        "signature.created",
        actor=person,
        obj=sig,
        after={"target": f"{target_type}:{target_id}", "content_hash": digest},
    )
    return sig
