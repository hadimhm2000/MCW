"""Second factor helpers: TOTP secrets, QR codes, recovery codes, one-time SMS codes."""

from __future__ import annotations

import hashlib
import hmac
import io
import secrets
from datetime import timedelta
from typing import TYPE_CHECKING

import pyotp
import qrcode
import qrcode.image.svg
from django.utils import timezone

from core.config import get_int, get_setting
from core.crypto import decrypt, encrypt
from identity.models import MfaChallenge, MfaRecoveryCode, MfaSetting

if TYPE_CHECKING:
    from identity.models import Person

ISSUER = "Karghahyar"
RECOVERY_CODES = 8


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, person: Person) -> str:
    return str(pyotp.TOTP(secret).provisioning_uri(name=person.employee_code, issuer_name=ISSUER))


def qr_svg(data: str) -> str:
    """An inline SVG QR code (no external service, no image file)."""
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    out = io.BytesIO()
    img.save(out)
    svg = out.getvalue().decode("utf-8")
    return svg[svg.index("<svg") :]


def check_totp(secret: str, code: str) -> bool:
    code = "".join(ch for ch in code if ch.isdigit())
    return len(code) == 6 and bool(pyotp.TOTP(secret).verify(code, valid_window=1))


def person_totp_secret(mfa: MfaSetting) -> str | None:
    return decrypt(mfa.totp_secret_enc)


def _code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def make_recovery_codes(person: Person) -> list[str]:
    """Replace the person's recovery codes with 8 new single-use codes (stored hashed)."""
    MfaRecoveryCode.objects.filter(person=person, used_at__isnull=True).update(used_at=timezone.now())
    codes = [f"{secrets.randbelow(10**10):010d}" for _ in range(RECOVERY_CODES)]
    MfaRecoveryCode.objects.bulk_create(
        [MfaRecoveryCode(person=person, code_hash=_code_hash(c)) for c in codes]
    )
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def use_recovery_code(person: Person, code: str) -> bool:
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) != 10:
        return False
    updated = MfaRecoveryCode.objects.filter(
        person=person, code_hash=_code_hash(digits), used_at__isnull=True
    ).update(used_at=timezone.now())
    return updated == 1


def new_sms_challenge(person: Person, kind: str = "login") -> tuple[MfaChallenge, str]:
    """A 6-digit code valid for `sms.otp_ttl_seconds`; only its hash is stored."""
    code = f"{secrets.randbelow(10**6):06d}"
    MfaChallenge.objects.filter(person=person, kind=kind, consumed_at__isnull=True).update(
        consumed_at=timezone.now()
    )
    challenge = MfaChallenge.objects.create(
        person=person,
        kind=kind,
        code_hash=_code_hash(code),
        expires_at=timezone.now() + timedelta(seconds=get_int("sms.otp_ttl_seconds")),
    )
    return challenge, code


def check_sms_challenge(person: Person, code: str, kind: str = "login") -> bool:
    challenge = (
        MfaChallenge.objects.select_for_update()
        .filter(person=person, kind=kind, consumed_at__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if challenge is None or challenge.expires_at <= timezone.now():
        return False
    if challenge.attempts >= get_int("sms.otp_max_attempts"):
        return False
    digits = "".join(ch for ch in code if ch.isdigit())
    if hmac.compare_digest(challenge.code_hash, _code_hash(digits)):
        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=["consumed_at"])
        return True
    challenge.attempts += 1
    challenge.save(update_fields=["attempts"])
    return False


def mfa_required(person: Person) -> bool:
    """'None' is not allowed for CEO posts, the templates in `mfa.required_templates`
    and holders of the permissions in `mfa.required_permissions` (decision 2)."""
    from org.access import acting_positions, effective_permissions

    templates = set(get_setting("mfa.required_templates"))
    perms = set(get_setting("mfa.required_permissions"))
    for position in acting_positions(person):
        if position.level == "ceo" or position.template.code in templates:
            return True
    return bool(perms & set(effective_permissions(person)))


def set_totp(person: Person, secret: str) -> MfaSetting:
    mfa, _ = MfaSetting.objects.get_or_create(person=person)
    mfa.method = "totp"
    mfa.totp_secret_enc = encrypt(secret)
    mfa.pending_totp_secret_enc = None
    mfa.enabled_at = timezone.now()
    mfa.save()
    return mfa
