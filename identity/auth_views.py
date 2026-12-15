"""Login, second factor, logout, "it wasn't me", security settings, sessions and kiosk (step 1.11)."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from core.activity import log_event
from core.config import get_int, get_setting
from core.crypto import decrypt, encrypt
from core.models import SmsKind
from core.permissions import public, require_login
from core.rls import system_context
from identity import auth, mfa
from identity.hr_import import clean_phone
from identity.models import Credential, LoginSession, MfaMethod, MfaSetting, Person
from identity.pins import PinError, hash_new_pin, verify_pin
from identity.sessions import DEVICE_COOKIE, end_session, hash_key, start_session
from identity.sms import queue_sms

PENDING_KEY = "kh_login_pending"
CHANGE_KEY = "kh_security_ok"
PHONE_KEY = "kh_new_phone"
KIOSK_COOKIE = "kh_kiosk"
_KIOSK_SALT = "karghahyar.kiosk"
PENDING_SECONDS = 300
CHANGE_SECONDS = 600


def kiosk_id(request: HttpRequest) -> str | None:
    value = request.COOKIES.get(KIOSK_COOKIE)
    if not value:
        return None
    try:
        return str(signing.Signer(salt=_KIOSK_SALT).unsign(value))
    except signing.BadSignature:
        return None


def _safe_next(request: HttpRequest, default: str = "/") -> str:
    target = request.POST.get("next") or request.GET.get("next") or default
    return target if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) else default


def _send_code(person: Person, kind: str, phone: str | None = None) -> None:
    _challenge, code = mfa.new_sms_challenge(person, kind=kind)
    text = f"کد تأیید MCW: {code}\nاین کد را به کسی ندهید."
    queue_sms(
        person_id=person.pk, phone=phone if phone is not None else person.phone, kind=SmsKind.OTP, text=text
    )


# --- login ---------------------------------------------------------------------------------------


def _complete_login(
    request: HttpRequest, person: Person, *, remember: bool, mfa_passed: bool, next_url: str | None = None
) -> HttpResponse:
    kiosk = kiosk_id(request) is not None
    device = request.COOKIES.get(DEVICE_COOKIE) or auth.new_device_cookie_value()
    request.COOKIES[DEVICE_COOKIE] = device  # so start_session records the device id
    with system_context():
        session = start_session(
            request,
            person,
            is_kiosk=kiosk,
            trusted_days=get_int("session.remember_days") if (remember and not kiosk) else 0,
        )
        if mfa_passed:
            LoginSession.objects.filter(pk=session.pk).update(mfa_at=timezone.now())
            session.mfa_at = timezone.now()
        log_event(
            "login.succeeded",
            actor=person,
            obj=person,
            after={"session": session.pk, "kiosk": kiosk, "mfa": mfa_passed},
            ip=auth.client_ip(request),
        )
        auth.send_login_notice(request, session)
    request.session.pop(PENDING_KEY, None)
    target = next_url or _safe_next(request)
    with system_context():
        setting = MfaSetting.objects.filter(person=person).first()
        if (setting is None or setting.method == MfaMethod.NONE) and mfa.mfa_required(person):
            messages.warning(request, "برای حساب شما مرحله دوم ورود اجباری است؛ آن را فعال کنید.")
            target = "/security/"
    response = HttpResponseRedirect(target)
    response.set_cookie(
        DEVICE_COOKIE, device, max_age=365 * 86400, httponly=True, samesite="Lax", secure=request.is_secure()
    )
    return response


@public
def login_view(request: HttpRequest) -> HttpResponse:
    if getattr(request, "person", None) is not None:
        return redirect(_safe_next(request))
    error = ""
    code = ""
    if request.method == "POST":
        code = request.POST.get("employee_code", "").strip()
        result = auth.check_pin_login(code, request.POST.get("pin", ""), auth.client_ip(request))
        if result.error:
            error = result.error
        elif result.person is not None:
            remember = request.POST.get("remember") == "1"
            if result.needs_mfa and not auth.device_trusted(request, result.person):
                request.session[PENDING_KEY] = {
                    "person": result.person.pk,
                    "remember": remember,
                    "at": timezone.now().timestamp(),
                    "next": _safe_next(request),
                    "sent": False,
                }
                return redirect("login_verify")
            return _complete_login(request, result.person, remember=remember, mfa_passed=False)
    return render(
        request,
        "auth/login.html",
        {
            "error": error,
            "code": code,
            "kiosk": kiosk_id(request) is not None,
            "kiosk_idle": get_int("kiosk.idle_seconds"),
            "next": request.GET.get("next", ""),
            "factory_name": _factory_name(),
        },
        status=200,
    )


def _factory_name() -> str:
    """The factory name from the settings table (shown on the login page; empty when not set)."""
    with system_context():
        value = get_setting("factory.name")
    return str(value or "")


def _pending(request: HttpRequest) -> tuple[Person | None, dict[str, Any]]:
    state = dict(request.session.get(PENDING_KEY) or {})
    if not state or timezone.now().timestamp() - state.get("at", 0) > PENDING_SECONDS:
        return None, {}
    with system_context():
        person = Person.objects.filter(pk=state["person"]).select_related("mfa").first()
    return person, state


@public
def login_verify(request: HttpRequest) -> HttpResponse:
    person, state = _pending(request)
    if person is None:
        request.session.pop(PENDING_KEY, None)
        messages.error(request, "زمان ورود تمام شد؛ دوباره وارد شوید.")
        return redirect("login")
    method = person.mfa.method
    error = ""
    with system_context(), transaction.atomic():
        if method == MfaMethod.SMS and (not state.get("sent") or request.POST.get("action") == "resend"):
            _send_code(person, "login")
            state["sent"] = True
            request.session[PENDING_KEY] = state
            if request.method == "POST":
                messages.success(request, "کد تازه فرستاده شد.")
                return redirect("login_verify")
        if request.method == "POST" and request.POST.get("action") != "resend":
            code = request.POST.get("code", "")
            ok = False
            if method == MfaMethod.TOTP:
                secret = mfa.person_totp_secret(person.mfa)
                ok = bool(secret and mfa.check_totp(secret, code)) or mfa.use_recovery_code(person, code)
            elif method == MfaMethod.SMS:
                ok = mfa.check_sms_challenge(person, code, kind="login")
            if not ok:
                log_event("login.mfa_failed", actor=None, obj=person, ip=auth.client_ip(request))
                error = "کد درست نیست یا منقضی شده است."
    if request.method == "POST" and request.POST.get("action") != "resend" and not error:
        return _complete_login(
            request,
            person,
            remember=bool(state.get("remember")),
            mfa_passed=True,
            next_url=state.get("next", "/"),
        )
    return render(request, "auth/verify.html", {"method": method, "error": error})


@require_login
def logout_view(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return render(request, "auth/logout.html", {})
    session = getattr(request, "login_session", None)
    kiosk = bool(session and session.is_kiosk)
    with system_context():
        log_event("logout", actor=request.person, obj=request.person)  # type: ignore[attr-defined]
        end_session(request, "logout")
    after = request.POST.get("next", "")
    # only an invite link may follow a logout (no open redirect)
    target = after if re.fullmatch(r"/i/[A-Za-z0-9_\-]{20,100}/", after) else "/login/"
    response = HttpResponseRedirect(target)
    if kiosk:
        # Shared device: wipe everything the browser kept for this person (section 18).
        response["Clear-Site-Data"] = '"cache", "storage"'
    return response


@public
def deny_view(request: HttpRequest, token: str) -> HttpResponse:
    if request.method == "POST":
        done = auth.deny_login(token)
        return render(request, "auth/deny.html", {"done": done, "posted": True})
    return render(request, "auth/deny.html", {"posted": False})


# --- second factor for the current session (step-up) -------------------------------------------------


@require_login
def security_verify(request: HttpRequest) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    setting = MfaSetting.objects.filter(person=person).first()
    method = setting.method if setting else MfaMethod.NONE
    target = _safe_next(request)
    error = ""
    if method == MfaMethod.NONE:
        return render(request, "security/verify.html", {"method": method, "next": target})
    with transaction.atomic():
        if method == MfaMethod.SMS and (request.method == "GET" or request.POST.get("action") == "resend"):
            _send_code(person, "step_up")
            if request.method == "POST":
                return redirect(f"/security/verify/?next={target}")
        if request.method == "POST" and request.POST.get("action") != "resend":
            if _check_factor(person, setting, request.POST.get("code", ""), kind="step_up"):
                LoginSession.objects.filter(pk=request.login_session.pk).update(mfa_at=timezone.now())  # type: ignore[attr-defined]
                log_event("login.step_up", actor=person, obj=person)
                return HttpResponseRedirect(target)
            error = "کد درست نیست یا منقضی شده است."
    return render(request, "security/verify.html", {"method": method, "next": target, "error": error})


def _check_factor(person: Person, setting: MfaSetting | None, code: str, *, kind: str) -> bool:
    if setting is None or setting.method == MfaMethod.NONE:
        return True
    if setting.method == MfaMethod.TOTP:
        secret = mfa.person_totp_secret(setting)
        return bool(secret and mfa.check_totp(secret, code)) or mfa.use_recovery_code(person, code)
    return mfa.check_sms_challenge(person, code, kind=kind)


# --- "my security settings" ------------------------------------------------------------------------


def _change_allowed(request: HttpRequest) -> bool:
    return timezone.now().timestamp() - float(request.session.get(CHANGE_KEY, 0)) < CHANGE_SECONDS


@require_login
def security_settings(request: HttpRequest) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    setting, _ = MfaSetting.objects.get_or_create(person=person)
    required = mfa.mfa_required(person)
    ctx: dict[str, Any] = {
        "setting": setting,
        "required": required,
        "nav": "me",
        "unlocked": _change_allowed(request),
        "phone_pending": request.session.get(PHONE_KEY),
    }
    action = request.POST.get("action", "") if request.method == "POST" else ""
    credential = Credential.objects.filter(person=person).first()

    with transaction.atomic():
        if action == "send_code" and setting.method == MfaMethod.SMS:
            _send_code(person, "change")
            messages.success(request, "کد به شماره شما فرستاده شد.")
            return redirect("security_settings")
        if action == "unlock":
            pin_ok = credential is not None and verify_pin(credential.pin_hash, request.POST.get("pin", ""))
            if pin_ok and _check_factor(person, setting, request.POST.get("code", ""), kind="change"):
                request.session[CHANGE_KEY] = timezone.now().timestamp()
                return redirect("security_settings")
            log_event("security.unlock_failed", actor=person, obj=person)
            messages.error(request, "رمز یا کد مرحله دوم درست نیست.")
            return redirect("security_settings")
        if action == "change_pin":
            if credential is None or not verify_pin(credential.pin_hash, request.POST.get("old_pin", "")):
                messages.error(request, "رمز فعلی درست نیست.")
            elif request.POST.get("new_pin") != request.POST.get("new_pin2"):
                messages.error(request, "رمز تازه و تکرار آن یکی نیستند.")
            else:
                try:
                    credential.pin_hash = hash_new_pin(request.POST.get("new_pin", ""))
                except PinError as exc:
                    messages.error(request, str(exc))
                else:
                    credential.pin_changed_at = timezone.now()
                    credential.save(update_fields=["pin_hash", "pin_changed_at", "updated_at"])
                    log_event("security.pin_changed", actor=person, obj=person)
                    messages.success(request, "رمز تغییر کرد.")
            return redirect("security_settings")
        if action == "forget_devices":
            LoginSession.objects.filter(person=person).update(trusted_until=None)
            log_event("security.devices_forgotten", actor=person, obj=person)
            messages.success(request, "دستگاه‌های به‌یادسپرده فراموش شدند.")
            return redirect("security_settings")
        if action == "phone_start":
            try:
                phone = clean_phone(request.POST.get("phone", ""))
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("security_settings")
            if not phone:
                messages.error(request, "شماره تازه را وارد کنید.")
                return redirect("security_settings")
            request.session[PHONE_KEY] = encrypt(phone).decode("ascii")
            _send_code(person, "phone", phone=phone)
            messages.success(request, "کد تأیید به شماره تازه فرستاده شد.")
            return redirect("security_settings")
        if action == "phone_confirm" and request.session.get(PHONE_KEY):
            phone = decrypt(request.session[PHONE_KEY].encode("ascii")) or ""
            if mfa.check_sms_challenge(person, request.POST.get("code", ""), kind="phone"):
                Person.objects.filter(pk=person.pk).update(phone=phone, updated_at=timezone.now())
                request.session.pop(PHONE_KEY, None)
                log_event("person.phone_changed", actor=person, obj=person)
                messages.success(request, "شماره تماس تغییر کرد.")
            else:
                messages.error(request, "کد درست نیست یا منقضی شده است.")
            return redirect("security_settings")

        # Everything below changes the second factor: PIN + current factor first ("unlock").
        if action and not _change_allowed(request):
            messages.error(request, "اول رمز و کد مرحله دوم فعلی را وارد کنید.")
            return redirect("security_settings")
        if action == "set_none":
            if required:
                messages.error(request, "برای حساب شما «بدون مرحله دوم» مجاز نیست.")
            else:
                before = setting.method
                setting.method, setting.totp_secret_enc, setting.enabled_at = MfaMethod.NONE, None, None
                setting.save()
                LoginSession.objects.filter(person=person).update(trusted_until=None)
                log_event(
                    "security.mfa_changed",
                    actor=person,
                    obj=person,
                    before={"method": before},
                    after={"method": "none"},
                )
                messages.success(request, "مرحله دوم خاموش شد.")
            return redirect("security_settings")
        if action == "totp_start":
            new_secret = mfa.new_totp_secret()
            setting.pending_totp_secret_enc = encrypt(new_secret)
            setting.save(update_fields=["pending_totp_secret_enc", "updated_at"])
            return redirect("security_settings")
        if action == "totp_confirm":
            pending = decrypt(setting.pending_totp_secret_enc)
            if pending and mfa.check_totp(pending, request.POST.get("code", "")):
                before = setting.method
                mfa.set_totp(person, pending)
                codes = mfa.make_recovery_codes(person)
                log_event(
                    "security.mfa_changed",
                    actor=person,
                    obj=person,
                    before={"method": before},
                    after={"method": "totp"},
                )
                return render(request, "security/codes.html", {"codes": codes, "nav": "me"})
            messages.error(request, "کد درست نیست؛ کد تازه برنامه را وارد کنید.")
            return redirect("security_settings")
        if action == "sms_start":
            if not person.phone:
                messages.error(request, "شماره تماسی ثبت نشده است.")
                return redirect("security_settings")
            _send_code(person, "mfa_setup")
            request.session["kh_sms_setup"] = True
            messages.success(request, "کد به شماره شما فرستاده شد.")
            return redirect("security_settings")
        if action == "sms_confirm":
            if mfa.check_sms_challenge(person, request.POST.get("code", ""), kind="mfa_setup"):
                before = setting.method
                setting.method, setting.totp_secret_enc, setting.enabled_at = (
                    MfaMethod.SMS,
                    None,
                    timezone.now(),
                )
                setting.save()
                request.session.pop("kh_sms_setup", None)
                log_event(
                    "security.mfa_changed",
                    actor=person,
                    obj=person,
                    before={"method": before},
                    after={"method": "sms"},
                )
                messages.success(request, "کد پیامکی فعال شد.")
            else:
                messages.error(request, "کد درست نیست یا منقضی شده است.")
            return redirect("security_settings")
        if action == "regen_codes" and setting.method == MfaMethod.TOTP:
            codes = mfa.make_recovery_codes(person)
            log_event("security.recovery_codes_renewed", actor=person, obj=person)
            return render(request, "security/codes.html", {"codes": codes, "nav": "me"})

    pending_secret = decrypt(setting.pending_totp_secret_enc) if ctx["unlocked"] else None
    if pending_secret:
        ctx["totp_secret"] = pending_secret
        ctx["totp_qr"] = mfa.qr_svg(mfa.totp_uri(pending_secret, person))
    ctx["sms_setup"] = request.session.get("kh_sms_setup", False)
    ctx["remember_days"] = get_int("session.remember_days")
    return render(request, "security/settings.html", ctx)


@require_login
def sessions_view(request: HttpRequest) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    current = request.login_session  # type: ignore[attr-defined]
    if request.method == "POST":
        now = timezone.now()
        with transaction.atomic():
            if request.POST.get("action") == "all":
                LoginSession.objects.filter(person=person, ended_at__isnull=True).update(
                    ended_at=now, end_reason="logout_all"
                )
                log_event("logout.everywhere", actor=person, obj=person)
                end_session(request, "logout_all")
                return HttpResponseRedirect("/login/")
            sid = request.POST.get("session_id", "")
            if sid.isdigit():
                LoginSession.objects.filter(person=person, pk=int(sid), ended_at__isnull=True).update(
                    ended_at=now, end_reason="ended_by_owner"
                )
                log_event("logout.session", actor=person, obj=person, after={"session": int(sid)})
        return redirect("sessions")
    rows = LoginSession.objects.filter(person=person, ended_at__isnull=True).order_by("-last_seen_at")
    return render(request, "security/sessions.html", {"rows": rows, "current": current, "nav": "me"})


@require_login
def recent_logins(request: HttpRequest) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    since = timezone.now() - timedelta(days=90)
    rows = (
        LoginSession.objects.filter(person=person, started_at__gte=since)
        .prefetch_related("notices")
        .order_by("-started_at")[:50]
    )
    return render(request, "security/logins.html", {"rows": rows, "nav": "me"})


def register_kiosk_cookie(response: HttpResponse, link_id: int) -> None:
    response.set_cookie(
        KIOSK_COOKIE,
        signing.Signer(salt=_KIOSK_SALT).sign(str(link_id)),
        max_age=5 * 365 * 86400,
        httponly=True,
        samesite="Lax",
    )


__all__ = ["hash_key", "kiosk_id", "register_kiosk_cookie"]
