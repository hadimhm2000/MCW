"""Login (section 5): personnel code + PIN, lockout, rate limit, second factor, login notices.

Error messages never reveal whether a personnel code exists.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from core.activity import log_event
from core.config import get_int, get_setting
from core.models import Notification, SmsKind
from core.rls import system_context
from core.templatetags.fa import format_jdate, to_fa_digits
from identity.models import Credential, LoginNotice, LoginSession, MfaMethod, MfaSetting, Person
from identity.pins import dummy_verify, verify_pin
from identity.sessions import DEVICE_COOKIE, hash_key

GENERIC_ERROR = "کد پرسنلی یا رمز درست نیست."
LOCKED_ERROR = "ورود فعلاً ممکن نیست؛ چند دقیقه بعد دوباره تلاش کنید یا با ادمین تماس بگیرید."
RATE_ERROR = "تعداد تلاش‌ها زیاد است؛ یک دقیقه صبر کنید."
OWNER_LOCKED_ERROR = "حساب شما قفل شده است؛ برای باز شدن با ادمین تماس بگیرید."


@dataclass
class LoginResult:
    person: Person | None = None
    error: str = ""
    needs_mfa: bool = False
    method: str = MfaMethod.NONE


def client_ip(request: HttpRequest) -> str:
    return str(request.META.get("REMOTE_ADDR") or "0.0.0.0")  # noqa: S104 (not a bind address)


def _rate_limited(ip: str, code: str) -> bool:
    """Fixed one-minute window per IP and per personnel code (setting login.rate_per_minute)."""
    limit = get_int("login.rate_per_minute")
    minute = int(timezone.now().timestamp() // 60)
    code_key = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
    over = False
    for key in (f"kh:rl:ip:{ip}:{minute}", f"kh:rl:code:{code_key}:{minute}"):
        cache.add(key, 0, timeout=120)
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=120)
            count = 1
        over = over or count > limit
    return over


def _unknown_code_failures(code: str) -> int:
    """Failed attempts for codes that do not exist are counted too, so the lock message
    appears the same way for real and fake codes."""
    key = "kh:fail:" + hashlib.sha256(code.encode("utf-8")).hexdigest()[:24]
    cache.add(key, 0, timeout=get_int("login.lock_minutes") * 60)
    try:
        return int(cache.incr(key))
    except ValueError:
        return 0


def check_pin_login(code: str, pin: str, ip: str) -> LoginResult:
    """Step 1 of the login. Runs as the system (nobody is logged in yet)."""
    code = code.strip()
    if _rate_limited(ip, code):
        dummy_verify(pin)
        return LoginResult(error=RATE_ERROR)
    with system_context(), transaction.atomic():
        person = Person.objects.filter(employee_code=code, deleted_at__isnull=True).first()
        credential = (
            Credential.objects.select_for_update().filter(person=person).first()
            if person is not None
            else None
        )
        if person is None or credential is None or not person.is_active:
            dummy_verify(pin)
            failures = _unknown_code_failures(code)
            return LoginResult(
                error=LOCKED_ERROR if failures > get_int("login.max_failed") else GENERIC_ERROR
            )
        now = timezone.now()
        if credential.locked_until and credential.locked_until > now:
            dummy_verify(pin)
            return LoginResult(error=LOCKED_ERROR)
        if not verify_pin(credential.pin_hash, pin):
            credential.failed_count += 1
            locked = credential.failed_count >= get_int("login.max_failed")
            if locked:
                credential.locked_until = now + timedelta(minutes=get_int("login.lock_minutes"))
                credential.failed_count = 0
            credential.save(update_fields=["failed_count", "locked_until", "updated_at"])
            log_event("login.failed", actor=None, obj=person, after={"locked": locked, "ip": ip})
            return LoginResult(error=LOCKED_ERROR if locked else GENERIC_ERROR)
        if credential.locked_by_owner_at:
            return LoginResult(error=OWNER_LOCKED_ERROR)
        if credential.failed_count:
            credential.failed_count = 0
            credential.save(update_fields=["failed_count", "updated_at"])
        mfa = MfaSetting.objects.filter(person=person).first()
        method = mfa.method if mfa else MfaMethod.NONE
        return LoginResult(person=person, needs_mfa=method != MfaMethod.NONE, method=method)


def device_trusted(request: HttpRequest, person: Person) -> bool:
    """'Remember this device': a session of this person on this device with trusted_until in the future."""
    device = request.COOKIES.get(DEVICE_COOKIE)
    if not device:
        return False
    with system_context():
        return LoginSession.objects.filter(
            person=person, device_id=hash_key(device), trusted_until__gt=timezone.now()
        ).exists()


def new_device_cookie_value() -> str:
    return secrets.token_urlsafe(32)


# --- login notice (section 5.3) -------------------------------------------------------------


def _site_url(request: HttpRequest | None) -> str:
    base = getattr(settings, "SITE_URL", "")
    if base:
        return str(base).rstrip("/")
    if request is not None:
        return request.build_absolute_uri("/").rstrip("/")
    return ""


def should_notify(session: LoginSession) -> bool:
    mode = get_setting("sms.login_mode")
    if mode == "off":
        return False
    if mode == "new_device":
        seen_before = (
            LoginSession.objects.filter(person_id=session.person_id, device_id=session.device_id)
            .exclude(pk=session.pk)
            .exists()
        )
        return not (session.device_id and seen_before)
    return True


def send_login_notice(request: HttpRequest | None, session: LoginSession) -> LoginNotice | None:
    """SMS: «ورود به کارگاه‌یار — date, time — device» + an "it wasn't me" link."""
    from identity.sms import queue_sms

    if not should_notify(session):
        return None
    token = secrets.token_urlsafe(32)
    person = session.person
    local = timezone.localtime(session.started_at)
    text = (
        f"ورود به کارگاه‌یار — {format_jdate(local.date())}، ساعت {to_fa_digits(local.strftime('%H:%M'))} — "
        f"دستگاه: {session.device_label or 'نامشخص'}. اگر شما نبودید روی لینک زیر بزنید:\n"
        f"{_site_url(request)}/login/deny/{token}/"
    )
    sms = queue_sms(person_id=person.pk, phone=person.phone, kind=SmsKind.LOGIN, text=text)
    return LoginNotice.objects.create(session=session, sms_log=sms, deny_token_hash=hash_key(token))


@transaction.atomic
def deny_login(token: str) -> bool:
    """'It wasn't me': lock the account (until an admin unlocks it), end every session, tell the admins."""
    now = timezone.now()
    with system_context():
        notice = (
            LoginNotice.objects.select_related("session__person")
            .filter(deny_token_hash=hash_key(token))
            .first()
        )
        if notice is None:
            return False
        updated = LoginNotice.objects.filter(pk=notice.pk, denied_at__isnull=True).update(
            denied_at=now, locked_account=True
        )
        if not updated:
            return True  # already used: the account is locked already
        person = notice.session.person
        Credential.objects.filter(person=person).update(locked_by_owner_at=now, updated_at=now)
        LoginSession.objects.filter(person=person, ended_at__isnull=True).update(
            ended_at=now, end_reason="denied"
        )
        log_event("login.denied_by_owner", actor=person, obj=person, after={"session": notice.session_id})
        notify_admins("login.denied", "حساب یک همکار به‌دلیل ورود ناشناس قفل شد", ref=person)
    return True


def notify_admins(kind: str, title: str, *, ref: Any = None) -> int:
    from org.models import PersonPosition

    today = timezone.localdate()
    admin_ids = set(
        PersonPosition.objects.filter(
            position__template__code="admin",
            position__status="active",
            person__status="active",
            starts_on__lte=today,
        )
        .exclude(ends_on__lt=today)
        .values_list("person_id", flat=True)
    )
    for admin_id in admin_ids:
        Notification.objects.create(
            person_id=admin_id,
            kind=kind,
            level="urgent",
            title=title,
            ref_type=ref._meta.model_name if ref is not None else "",
            ref_id=str(ref.pk) if ref is not None else "",
        )
    return len(admin_ids)


@transaction.atomic
def unlock_account(*, actor: Person, person: Person) -> None:
    with system_context():
        Credential.objects.filter(person=person).update(
            locked_by_owner_at=None, locked_until=None, failed_count=0, updated_at=timezone.now()
        )
        log_event("login.unlocked", actor=actor, obj=person)
