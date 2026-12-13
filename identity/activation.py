"""Account activation links for many people at once (owner's decision, 2026-12-13).

After the people are imported, an admin makes one single-use link per person who has no PIN yet and
downloads them as an Excel file to send out. The person opens the link, confirms the personnel code,
types their own mobile number and a new PIN. When `account.activation_sms` is on, a code is sent to
that mobile number first. Tokens exist only in the downloaded file; the database keeps their hashes.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font

from core.activity import log_event
from core.config import get_setting
from core.templatetags.fa import format_jdatetime
from identity import invites
from identity.hr_import import clean_phone
from identity.models import Credential, InviteLink, InvitePurpose, Person, PersonStatus
from identity.pins import hash_new_pin
from org.models import PersonPosition

WRONG_CODE = "کد پرسنلی با این لینک یکی نیست."
PIN_MISMATCH = "رمز و تکرار آن یکی نیستند."


class ActivationError(ValueError):
    """Message is safe to show (Persian)."""


@dataclass
class IssuedLink:
    person: Person
    post: str
    token: str
    expires_at: datetime


def people_without_pin() -> QuerySet[Person]:
    """Active people who have never set a PIN (call inside system_context)."""
    return (
        Person.objects.filter(status=PersonStatus.ACTIVE, deleted_at__isnull=True)
        .filter(credential__isnull=True)
        .order_by("employee_code")
    )


def _post_titles(person_ids: list[int]) -> dict[int, str]:
    today = timezone.localdate()
    rows = (
        PersonPosition.objects.filter(person_id__in=person_ids, is_primary=True)
        .filter(Q(ends_on__isnull=True) | Q(ends_on__gte=today))
        .values_list("person_id", "position__title")
    )
    return dict(rows)


@transaction.atomic
def issue_links(*, actor: Person, people: list[Person]) -> list[IssuedLink]:
    """One new activation link per person; their older unused activation links are revoked."""
    ids = [str(p.pk) for p in people]
    InviteLink.objects.filter(
        purpose=InvitePurpose.ACTIVATE_ACCOUNT,
        target_type="person",
        target_id__in=ids,
        used_at__isnull=True,
        revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())
    posts = _post_titles([p.pk for p in people])
    issued: list[IssuedLink] = []
    for person in people:
        created = invites.create_invite(
            actor=actor,
            purpose=InvitePurpose.ACTIVATE_ACCOUNT,
            target_type="person",
            target_id=str(person.pk),
        )
        issued.append(IssuedLink(person, posts.get(person.pk, ""), created.token, created.link.expires_at))
    log_event("invite.activation_batch", actor=actor, obj=actor, after={"count": len(issued)})
    return issued


def links_xlsx(issued: list[IssuedLink], base_url: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None  # noqa: S101
    ws.title = "لینک‌ها"
    ws.sheet_view.rightToLeft = True
    ws.append(["کد پرسنلی", "نام و نام خانوادگی", "پست", "لینک فعال‌سازی", "معتبر تا"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in issued:
        ws.append(
            [
                row.person.employee_code,
                row.person.full_name,
                row.post,
                f"{base_url}/i/{row.token}/",
                format_jdatetime(row.expires_at),
            ]
        )
    for col, width in zip("ABCDE", (12, 26, 28, 70, 18), strict=True):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def sms_check_on() -> bool:
    return bool(get_setting("account.activation_sms"))


def check_form(target: Person, employee_code: str, phone: str, pin: str, pin2: str) -> tuple[str, str]:
    """Validate the activation form; returns (clean phone, PIN hash)."""
    if employee_code.strip() != target.employee_code:
        raise ActivationError(WRONG_CODE)
    try:
        clean = clean_phone(phone)
    except ValueError as exc:
        raise ActivationError(str(exc)) from exc
    if not clean:
        raise ActivationError("شماره موبایل را وارد کنید.")
    if pin != pin2:
        raise ActivationError(PIN_MISMATCH)
    return clean, hash_new_pin(pin)  # PinError (a ValueError) explains a weak password


def finish(*, token: str, target: Person, phone: str, pin_hash: str) -> None:
    """Use the link (single use), save the mobile number and the PIN. Call inside system_context."""
    try:
        invites.claim(token, target)
    except invites.InviteError as exc:
        raise ActivationError(str(exc)) from exc
    changed = target.phone != phone
    if changed:
        target.phone = phone
        target.save(update_fields=["phone", "updated_at"])
    Credential.objects.update_or_create(
        person=target,
        defaults={
            "pin_hash": pin_hash,
            "pin_changed_at": timezone.now(),
            "failed_count": 0,
            "locked_until": None,
        },
    )
    log_event(
        "account.activated",
        actor=target,
        obj=target,
        after={"phone_changed": changed, "sms_checked": sms_check_on()},
    )
