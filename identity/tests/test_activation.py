"""Activation links for many people: one single-use link each, downloaded as Excel; the person types
the personnel code, their own mobile number and a new PIN (an SMS check only when the setting is on)."""

from __future__ import annotations

import io
import re
from typing import Any

import pytest
from django.test import Client
from openpyxl import load_workbook

from core.config import set_setting
from core.models import ActivityEvent
from identity.models import Credential, InviteLink, Person
from identity.pins import hash_pin
from identity.sms import MockSmsProvider

pytestmark = pytest.mark.django_db
PIN = "Kargah#2026"


def _links(admin: Person, login_as: Any) -> dict[str, str]:
    client = login_as(admin)
    page = client.get("/people/activation-links/")
    assert page.status_code == 200
    response = client.post("/people/activation-links/")
    assert response["Content-Disposition"].endswith('"activation-links.xlsx"')
    ws = load_workbook(io.BytesIO(response.content)).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))  # type: ignore[union-attr]
    return {str(r[0]): str(r[3]) for r in rows}


@pytest.fixture
def admin(admin_person: Person) -> Person:
    Credential.objects.create(person=admin_person, pin_hash=hash_pin(PIN))
    return admin_person


def test_links_for_everyone_without_a_pin_and_activation_without_sms(admin, make_person, login_as) -> None:
    newcomer = make_person(phone="")
    links = _links(admin, login_as)
    assert set(links) == {newcomer.employee_code}  # the admin already has a PIN
    path = re.sub(r"^https?://[^/]+", "", links[newcomer.employee_code])
    stranger = Client()
    assert "۲۴" in login_as(admin).get("/people/activation-links/").content.decode()
    page = stranger.get(path).content.decode()
    assert "شماره موبایل" in page and "ارسال کد پیامکی" not in page
    wrong = stranger.post(
        path, {"action": "form", "employee_code": "x", "phone": "09121112233", "pin": PIN, "pin2": PIN}
    )
    assert "کد پرسنلی با این لینک یکی نیست" in wrong.content.decode()
    form = {"action": "form", "employee_code": newcomer.employee_code, "phone": "+989121112233"}
    assert "یکی نیستند" in stranger.post(path, {**form, "pin": PIN, "pin2": "1111"}).content.decode()
    done = stranger.post(path, {**form, "pin": PIN, "pin2": PIN})
    assert done.status_code == 302
    newcomer.refresh_from_db()
    assert newcomer.phone == "09121112233"
    assert Credential.objects.filter(person=newcomer).exists()
    event = ActivityEvent.objects.filter(action="account.activated").latest("id")
    assert "0912" not in str(event.after) and PIN not in str(event.after)
    # single use
    assert "قبلاً استفاده شده" in Client().get(path).content.decode()
    assert InviteLink.objects.get(used_by=newcomer).used_at is not None


def test_new_batch_revokes_old_unused_links(admin, make_person, login_as) -> None:
    person = make_person()
    first = _links(admin, login_as)[person.employee_code]
    second = _links(admin, login_as)[person.employee_code]
    assert first != second
    assert "معتبر نیست" in Client().get(re.sub(r"^https?://[^/]+", "", first)).content.decode()
    assert InviteLink.objects.filter(target_id=str(person.pk), revoked_at__isnull=True).count() == 1


def test_sms_check_sends_to_the_typed_number(
    admin, make_person, login_as, django_capture_on_commit_callbacks
) -> None:
    set_setting("account.activation_sms", True, actor=None)
    person = make_person(phone="09120000000")
    path = re.sub(r"^https?://[^/]+", "", _links(admin, login_as)[person.employee_code])
    c = Client()
    with django_capture_on_commit_callbacks(execute=True):
        r = c.post(
            path,
            {
                "action": "form",
                "employee_code": person.employee_code,
                "phone": "09127776655",
                "pin": PIN,
                "pin2": PIN,
            },
        )
    assert "کد پیامک‌شده" in r.content.decode()
    assert MockSmsProvider.OUTBOX[-1].phone == "09127776655"
    assert not Credential.objects.filter(person=person).exists()
    assert "درست نیست" in c.post(path, {"action": "sms", "code": "000000"}).content.decode()
    code = re.findall(r"\b(\d{6})\b", MockSmsProvider.OUTBOX[-1].text)[0]
    assert c.post(path, {"action": "sms", "code": code}).status_code == 302
    person.refresh_from_db()
    assert person.phone == "09127776655" and Credential.objects.filter(person=person).exists()


def test_only_people_managers_make_links(make_person, login_as) -> None:
    worker = make_person()
    Credential.objects.create(person=worker, pin_hash=hash_pin(PIN))
    client = login_as(worker)
    assert client.get("/people/activation-links/").status_code in (403, 404)
    assert client.post("/people/activation-links/").status_code in (403, 404)
    assert not InviteLink.objects.exists()


def test_signed_in_admin_opening_someone_elses_link_does_not_use_it(admin, make_person, login_as) -> None:
    newcomer = make_person(phone="")
    path = re.sub(r"^https?://[^/]+", "", _links(admin, login_as)[newcomer.employee_code])
    client = login_as(admin)
    page = client.get(path).content.decode()
    assert "خروج و ادامه فعال‌سازی" in page and "برای حساب دیگری" not in page
    client.post(path)  # even a POST as the admin must not burn the link
    assert InviteLink.objects.get(target_id=str(newcomer.pk), revoked_at__isnull=True).used_at is None
    out = client.post("/logout/", {"next": path})
    assert out.status_code == 302 and out["Location"] == path
    assert "شماره موبایل" in client.get(path).content.decode()


def test_logout_never_redirects_outside_invite_links(admin, login_as) -> None:
    out = login_as(admin).post("/logout/", {"next": "https://evil.example/"})
    assert out["Location"] == "/login/"
