"""Step 1.11: login, lockout, rate limit, second factor, login notice, sessions, kiosk, invites."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pyotp
import pytest
from django.test import Client
from django.utils import timezone

from core.config import set_setting
from core.models import ActivityEvent, Notification, SmsLog
from identity import invites, mfa
from identity.auth import GENERIC_ERROR, LOCKED_ERROR, OWNER_LOCKED_ERROR, RATE_ERROR
from identity.models import (
    Credential,
    InviteLink,
    InviteRequest,
    LoginSession,
    MfaChallenge,
    MfaSetting,
    Person,
)
from identity.pins import hash_pin
from identity.sms import MockSmsProvider
from org.models import PersonPosition

pytestmark = pytest.mark.django_db
PIN = "2580"


@pytest.fixture(autouse=True)
def _clean_outbox() -> Any:
    from django.core.cache import cache

    cache.clear()
    MockSmsProvider.OUTBOX.clear()
    MockSmsProvider.fail_next = 0
    yield
    MockSmsProvider.OUTBOX.clear()


@pytest.fixture
def user(org_tree, make_person) -> Person:
    person: Person = make_person(phone="09121234567")
    Credential.objects.create(person=person, pin_hash=hash_pin(PIN))
    PersonPosition.objects.create(person=person, position=org_tree["worker_a"])
    return person


def _login(client: Client, code: str, pin: str = PIN, **extra: Any) -> Any:
    return client.post("/login/", {"employee_code": code, "pin": pin, **extra})


def _codes_sent() -> list[str]:
    return [m for msg in MockSmsProvider.OUTBOX for m in re.findall(r"\b(\d{6})\b", msg.text)]


# --- PIN login ------------------------------------------------------------------------------------


def test_login_and_generic_errors(client, user, django_capture_on_commit_callbacks):
    r = _login(client, user.employee_code, "1397")
    assert GENERIC_ERROR in r.content.decode()
    r = _login(client, "no-such-code", "1397")
    assert GENERIC_ERROR in r.content.decode()  # same message: no user enumeration
    with django_capture_on_commit_callbacks(execute=True):
        r = _login(client, user.employee_code)
    assert r.status_code == 302 and r["Location"] == "/"
    assert LoginSession.objects.filter(person=user, ended_at__isnull=True).count() == 1
    assert client.get("/me/").status_code == 200
    dump = str(list(ActivityEvent.objects.values_list("before", "after")))
    assert PIN not in dump


def test_lockout_after_max_failures(client, user):
    for _ in range(4):
        assert GENERIC_ERROR in _login(client, user.employee_code, "1397").content.decode()
    assert LOCKED_ERROR in _login(client, user.employee_code, "1397").content.decode()
    # Even the right PIN is refused while locked.
    assert LOCKED_ERROR in _login(client, user.employee_code).content.decode()
    Credential.objects.filter(person=user).update(locked_until=timezone.now() - timedelta(seconds=1))
    assert _login(client, user.employee_code).status_code == 302


def test_unknown_codes_lock_the_same_way(client):
    for _ in range(5):
        _login(client, "ghost", "1397")
    assert LOCKED_ERROR in _login(client, "ghost", "1397").content.decode()


def test_rate_limit(client, user):
    set_setting("login.rate_per_minute", 3, actor=None)
    for _ in range(3):
        _login(client, "x", "1397")
    assert RATE_ERROR in _login(client, user.employee_code).content.decode()


# --- second factor ----------------------------------------------------------------------------------


def _enable_totp(person: Person) -> str:
    secret = mfa.new_totp_secret()
    mfa.set_totp(person, secret)
    return secret


def test_totp_login_and_no_bypass(client, user, django_capture_on_commit_callbacks):
    secret = _enable_totp(user)
    r = _login(client, user.employee_code)
    assert r["Location"] == "/login/verify/"
    # Bypass attempt: the PIN step alone gives no session.
    assert client.get("/me/").status_code == 302
    assert not LoginSession.objects.filter(person=user).exists()
    r = client.post("/login/verify/", {"code": "000000"})
    assert "کد درست نیست" in r.content.decode()
    with django_capture_on_commit_callbacks(execute=True):
        r = client.post("/login/verify/", {"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 302
    session = LoginSession.objects.get(person=user)
    assert session.mfa_at is not None


def test_recovery_code_works_once(client, user):
    _enable_totp(user)
    codes = mfa.make_recovery_codes(user)
    _login(client, user.employee_code)
    assert client.post("/login/verify/", {"code": codes[0]}).status_code == 302
    client.cookies.clear()
    c2 = Client()
    _login(c2, user.employee_code)
    assert "کد درست نیست" in c2.post("/login/verify/", {"code": codes[0]}).content.decode()


def test_sms_code_login_and_expiry(client, user, django_capture_on_commit_callbacks):
    MfaSetting.objects.create(person=user, method="sms")
    _login(client, user.employee_code)
    with django_capture_on_commit_callbacks(execute=True):
        client.get("/login/verify/")
    code = _codes_sent()[-1]
    assert not SmsLog.objects.filter(person=user, kind="otp").exclude(status="sent").exists()
    # Expired code is refused.
    MfaChallenge.objects.filter(person=user).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert "منقضی" in client.post("/login/verify/", {"code": code}).content.decode()
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/login/verify/", {"action": "resend"})
    code = _codes_sent()[-1]
    assert client.post("/login/verify/", {"code": code}).status_code == 302


def test_sms_code_max_attempts(user):
    from django.db import transaction

    with transaction.atomic():
        _challenge, code = mfa.new_sms_challenge(user)
        for _ in range(5):
            assert not mfa.check_sms_challenge(user, "000000")
        assert not mfa.check_sms_challenge(user, code)  # too many tries: even the right code fails


def test_remember_device_skips_second_factor(client, user):
    secret = _enable_totp(user)
    _login(client, user.employee_code, remember="1")
    client.post("/login/verify/", {"code": pyotp.TOTP(secret).now()})
    assert LoginSession.objects.get(person=user).trusted_until is not None
    client.post("/logout/")
    r = _login(client, user.employee_code)
    assert r["Location"] == "/"  # trusted device: no second step


def test_mfa_cannot_be_disabled_for_required_accounts(client, admin_person, login_as):
    Credential.objects.create(person=admin_person, pin_hash=hash_pin(PIN))
    secret = _enable_totp(admin_person)
    login_as(admin_person)
    client.post("/security/", {"action": "unlock", "pin": PIN, "code": pyotp.TOTP(secret).now()})
    client.post("/security/", {"action": "set_none"})
    assert MfaSetting.objects.get(person=admin_person).method == "totp"


def test_changing_method_needs_pin_and_current_factor(client, user, login_as):
    secret = _enable_totp(user)
    login_as(user)
    client.post("/security/", {"action": "set_none"})
    assert MfaSetting.objects.get(person=user).method == "totp"  # not unlocked yet
    client.post("/security/", {"action": "unlock", "pin": PIN, "code": "000000"})
    client.post("/security/", {"action": "set_none"})
    assert MfaSetting.objects.get(person=user).method == "totp"
    client.post("/security/", {"action": "unlock", "pin": PIN, "code": pyotp.TOTP(secret).now()})
    client.post("/security/", {"action": "set_none"})
    assert MfaSetting.objects.get(person=user).method == "none"


def test_step_up_unlocks_second_factor_pages(client, admin_person, login_as):
    secret = _enable_totp(admin_person)
    login_as(admin_person)
    assert client.get("/people/import/")["Location"].startswith("/security/verify/")
    r = client.post(
        "/security/verify/?next=/people/import/",
        {"code": pyotp.TOTP(secret).now(), "next": "/people/import/"},
    )
    assert r["Location"] == "/people/import/"
    assert client.get("/people/import/").status_code == 200


# --- SMS provider -------------------------------------------------------------------------------------


def test_sms_task_retries_then_sends(user, django_capture_on_commit_callbacks):
    from identity.sms import queue_sms
    from identity.tasks import send_sms

    MockSmsProvider.fail_next = 2
    log = queue_sms(person_id=user.pk, phone=user.phone, kind="otp", text="کد 123456")  # on_commit not run
    # Eager Celery does not re-run retries inline, so play the worker: run attempts with the retry counter.
    from celery.exceptions import Retry

    outcomes = []
    for n in range(3):
        send_sms.push_request(id=f"test-{n}", retries=n, is_eager=True, called_directly=False)
        try:
            outcomes.append(send_sms.run(log.pk, user.phone, "کد 123456"))
        except Retry:
            outcomes.append("retry")
        finally:
            send_sms.pop_request()
    assert outcomes == ["retry", "retry", "sent"]
    log.refresh_from_db()
    assert log.status == "sent" and log.attempts == 3
    assert [f.name for f in SmsLog._meta.fields if "text" in f.name or "body" in f.name] == []


# --- login notice and "it wasn't me" ------------------------------------------------------------------


def test_login_notice_and_deny(client, user, admin_person, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        _login(client, user.employee_code)
    text = MockSmsProvider.OUTBOX[-1].text
    assert text.startswith("ورود به کارگاه‌یار — ") and "ساعت" in text and "دستگاه" in text
    match = re.search(r"/login/deny/([\w-]+)/", text)
    assert match is not None
    token = match.group(1)
    other = Client()
    assert other.post(f"/login/deny/{token}/").status_code == 200
    cred = Credential.objects.get(person=user)
    assert cred.locked_by_owner_at is not None
    assert not LoginSession.objects.filter(person=user, ended_at__isnull=True).exists()
    assert client.get("/me/").status_code == 302  # the session is gone
    assert Notification.objects.filter(person=admin_person, kind="login.denied").exists()
    assert OWNER_LOCKED_ERROR in _login(Client(), user.employee_code).content.decode()
    assert "معتبر نیست" in Client().post("/login/deny/bad-token/").content.decode()


def test_login_notice_only_on_new_device(client, user, django_capture_on_commit_callbacks):
    set_setting("sms.login_mode", "new_device", actor=None)
    with django_capture_on_commit_callbacks(execute=True):
        _login(client, user.employee_code)
        client.post("/logout/")
        _login(client, user.employee_code)
    assert len(MockSmsProvider.OUTBOX) == 1


# --- sessions and kiosk --------------------------------------------------------------------------------


def test_logout_everywhere(user):
    a, b = Client(), Client()
    _login(a, user.employee_code)
    _login(b, user.employee_code)
    assert LoginSession.objects.filter(person=user, ended_at__isnull=True).count() == 2
    a.post("/security/sessions/", {"action": "all"})
    assert LoginSession.objects.filter(person=user, ended_at__isnull=True).count() == 0
    assert b.get("/me/").status_code == 302


def test_idle_timeout(client, user):
    _login(client, user.employee_code)
    LoginSession.objects.filter(person=user).update(last_seen_at=timezone.now() - timedelta(hours=9))
    assert client.get("/me/").status_code == 302


def test_kiosk_logout_wipes_local_data(client, user, admin_person, login_as):
    created = invites.create_invite(
        actor=admin_person, purpose="register_kiosk", target_type="kiosk", target_id="1"
    )
    login_as(admin_person)
    r = client.post(f"/i/{created.token}/")
    assert "کیوسک" in r.content.decode() and "kh_kiosk" in r.cookies
    client.post("/logout/")
    _login(client, user.employee_code)
    session = LoginSession.objects.get(person=user, ended_at__isnull=True)
    assert session.is_kiosk and session.trusted_until is None
    assert 'data-kiosk-idle="120"' in client.get("/me/").content.decode()
    r = client.post("/logout/")
    assert r["Clear-Site-Data"] == '"cache", "storage"'


# --- invites ----------------------------------------------------------------------------------------------


def test_invite_token_is_hashed_single_use_and_expires(user, admin_person, make_person):
    created = invites.create_invite(
        actor=user, purpose="add_colleague", target_type="person", target_id=str(user.pk)
    )
    link = created.link
    assert created.token not in link.token_hash and len(created.token) >= 43
    assert link.expires_at - link.created_at <= timedelta(hours=24, seconds=1)
    other = make_person()
    _used, req = invites.use_invite(created.token, other)
    assert req is not None and req.status == "pending"  # add-colleague needs approval: only a request
    with pytest.raises(invites.InviteError):
        invites.use_invite(created.token, admin_person)
    expired = invites.create_invite(
        actor=user, purpose="add_colleague", target_type="person", target_id=str(user.pk)
    )
    InviteLink.objects.filter(pk=expired.link.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(invites.InviteError):
        invites.use_invite(expired.token, other)
    revoked = invites.create_invite(
        actor=user, purpose="add_colleague", target_type="person", target_id=str(user.pk)
    )
    invites.revoke(actor=user, link=revoked.link)
    with pytest.raises(invites.InviteError):
        invites.use_invite(revoked.token, other)
    assert invites.active_links(user) == []
    assert ActivityEvent.objects.filter(action__startswith="invite.").count() >= 5


def test_invite_purpose_permissions(user):
    with pytest.raises(invites.InviteError):
        invites.create_invite(actor=user, purpose="register_kiosk", target_type="kiosk", target_id="1")


def test_using_link_requires_login(client, user):
    created = invites.create_invite(
        actor=user, purpose="add_colleague", target_type="person", target_id=str(user.pk)
    )
    r = client.get(f"/i/{created.token}/")
    assert r.status_code == 302 and r["Location"].startswith("/login/")


def test_account_activation_link(client, admin_person, make_person, django_capture_on_commit_callbacks):
    newcomer = make_person(phone="09129998877")
    created = invites.create_invite(
        actor=admin_person, purpose="activate_account", target_type="person", target_id=str(newcomer.pk)
    )
    url = f"/i/{created.token}/"
    assert (
        "کد پرسنلی با این لینک یکی نیست"
        in client.post(url, {"action": "code", "employee_code": "x"}).content.decode()
    )
    with django_capture_on_commit_callbacks(execute=True):
        client.post(url, {"action": "code", "employee_code": newcomer.employee_code})
    assert MockSmsProvider.OUTBOX[-1].phone == "09129998877"
    code = _codes_sent()[-1]
    r = client.post(url, {"action": "pin", "code": code, "pin": "4826", "pin2": "4826"})
    assert r.status_code == 302
    assert Credential.objects.filter(person=newcomer).exists()
    assert InviteLink.objects.get(pk=created.link.pk).used_by_id == newcomer.pk
    assert not InviteRequest.objects.exists()


def test_two_people_racing_for_one_link_only_one_wins(org_tree, make_person):
    """claim() is one conditional UPDATE: whoever comes second gets zero rows, even if both read the link first."""
    owner, a, b = make_person(), make_person(), make_person()
    created = invites.create_invite(
        actor=owner, purpose="add_colleague", target_type="person", target_id=str(owner.pk)
    )
    link = invites.find(created.token)
    assert link is not None and invites.is_usable(link)  # both "see" a usable link
    invites.use_invite(created.token, a)
    with pytest.raises(invites.InviteError):
        invites.use_invite(created.token, b)
    assert InviteRequest.objects.count() == 1
