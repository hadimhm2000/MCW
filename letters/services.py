"""Letters (map 10): drafts, numbering, signed sending, «دیدم», reply, referral, archive, secretariat.

- Numbering is `year/serial` per Jalali year, taken under a row lock on letter_counters, so two letters
  sent at the same moment never get the same number (a unique constraint backs it up).
- Sending needs `letter.send`, the same signature popup as forms (drawing + PIN) and locks the content
  with a SHA-256 fingerprint. Executive users without `letter.send` use «ثبت درخواست» instead.
- Notifications never carry the subject or the body.
- Reply deadlines are followed by the generic escalation engine (source "letter_deadline").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

import jdatetime
from django.db import connection, transaction
from django.db.models import BooleanField, Q, QuerySet
from django.db.models.expressions import RawSQL
from django.utils import timezone

from core.activity import log_event
from core.jalali import parse_user_date
from core.notifications import notify
from core.rls import current_person_id, system_context
from core.text import search_key
from forms import signing
from identity.models import Person
from letters.models import (
    Confidentiality,
    Letter,
    LetterAction,
    LetterFile,
    LetterKind,
    LetterRecipient,
    LetterStatus,
    RecipientKind,
    RecipientStatus,
    Urgency,
)
from org.access import can
from work import routing

LETTER_TRANSITIONS: dict[str, set[str]] = {
    LetterStatus.DRAFT: {LetterStatus.SENT, LetterStatus.CANCELLED},
    LetterStatus.SENT: set(),
    LetterStatus.CANCELLED: set(),
}
RECIPIENT_TRANSITIONS: dict[str, set[str]] = {
    RecipientStatus.NEW: {RecipientStatus.SEEN},
    RecipientStatus.SEEN: {RecipientStatus.REPLIED, RecipientStatus.FORWARDED, RecipientStatus.ARCHIVED},
    RecipientStatus.REPLIED: {RecipientStatus.FORWARDED, RecipientStatus.ARCHIVED},
    RecipientStatus.FORWARDED: {RecipientStatus.REPLIED, RecipientStatus.ARCHIVED},
    RecipientStatus.ARCHIVED: set(),
}
OPEN_FOR_REPLY = (RecipientStatus.NEW, RecipientStatus.SEEN)


class LetterError(ValueError):
    """User-facing (Persian) refusal."""


# --- numbering -----------------------------------------------------------------------------------


def jalali_year(now: datetime | None = None) -> int:
    local = timezone.localtime(now or timezone.now())
    return int(jdatetime.date.fromgregorian(date=local.date()).year)


def next_number(year: int) -> int:
    """Next serial of `year` under a row lock (call inside a transaction)."""
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO letter_counters (year, last_serial) VALUES (%s, 0) ON CONFLICT (year) DO NOTHING",
            [year],
        )
        cur.execute(
            "UPDATE letter_counters SET last_serial = last_serial + 1 WHERE year = %s RETURNING last_serial",
            [year],
        )  # UPDATE takes the row lock: concurrent senders wait here, one after the other
        row = cur.fetchone()
    return int(row[0]) if row else 0


def _number(letter: Letter) -> None:
    year = jalali_year()
    with system_context():
        serial = next_number(year)
    letter.year, letter.serial = year, serial
    letter.number_text = f"{year}/{serial:04d}"


# --- helpers -------------------------------------------------------------------------------------


def _move_letter(letter: Letter, to: str) -> None:
    if to not in LETTER_TRANSITIONS[letter.status]:
        raise LetterError("این تغییر وضعیت مجاز نیست.")
    letter.status = to


def _move_recipient(row: LetterRecipient, to: str) -> None:
    if row.status == to:
        return
    if to not in RECIPIENT_TRANSITIONS[row.status]:
        raise LetterError("این کار برای این نامه ممکن نیست.")
    row.status = to


def _action(letter: Letter, actor: Person, action: str, note: str = "", to: Person | None = None) -> None:
    with system_context():
        LetterAction.objects.create(letter=letter, actor=actor, action=action, note=note[:500], to_person=to)


def _people(ids: list[int]) -> list[Person]:
    with system_context():
        found = {p.pk: p for p in Person.objects.filter(pk__in=ids, deleted_at__isnull=True)}
    return [found[i] for i in dict.fromkeys(ids) if i in found]


def _refresh_search(letter: Letter, sender_name: str) -> None:
    letter.search_text = search_key(
        " ".join(
            [letter.number_text, letter.subject, sender_name, letter.external_sender, letter.external_number]
        )
    )


def parse_due(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        day = parse_user_date(raw)
    except ValueError as exc:
        raise LetterError(str(exc)) from exc
    return timezone.make_aware(datetime.combine(day, time(23, 59)))


def fingerprint(letter: Letter) -> str:
    with system_context():
        recipients = sorted(
            letter.recipients.exclude(kind=RecipientKind.REF).values_list("person_id", "kind")
        )
    return signing.content_hash(
        {
            "letter": letter.pk,
            "number": letter.number_text,
            "sender": letter.sender_id,
            "subject": letter.subject,
            "body": letter.body,
            "recipients": [list(r) for r in recipients],
            "confidentiality": letter.confidentiality,
        }
    )


# --- drafts --------------------------------------------------------------------------------------


@dataclass
class Draft:
    subject: str
    body: str
    to: list[int]
    cc: list[int]
    confidentiality: str = Confidentiality.NORMAL
    urgency: str = Urgency.NORMAL
    reply_due: str = ""
    letterhead_id: int | None = None


def _clean(d: Draft) -> Draft:
    d.subject = d.subject.strip()[:250]
    if not d.subject:
        raise LetterError("موضوع نامه را بنویسید.")
    if d.confidentiality not in Confidentiality.values:
        raise LetterError("سطح محرمانگی نامعتبر است.")
    if d.urgency not in Urgency.values:
        raise LetterError("درجه فوریت نامعتبر است.")
    d.body = d.body[:20000]
    return d


def _set_recipients(letter: Letter, to: list[int], cc: list[int], actor: Person) -> None:
    """Make the draft's To/Cc list match the form; rows that stay are kept as they are."""
    with system_context():
        wanted: dict[int, str] = {}
        pairs: tuple[tuple[str, list[int]], ...] = ((RecipientKind.TO, to), (RecipientKind.CC, cc))
        for kind, ids in pairs:
            for person in _people(ids):
                if person.pk != letter.sender_id:
                    wanted.setdefault(person.pk, kind)
        current = letter.recipients.filter(kind__in=(RecipientKind.TO, RecipientKind.CC))
        dropped = [r.pk for r in current if wanted.get(r.person_id) != r.kind]
        if dropped:  # only a draft's list is edited (migration letters 0003 allows this one delete)
            LetterRecipient.objects.filter(pk__in=dropped).delete()
        kept = set(current.exclude(pk__in=dropped).values_list("person_id", flat=True))
        for pid, kind in wanted.items():
            if pid not in kept:
                LetterRecipient.objects.create(letter=letter, person_id=pid, kind=kind, added_by=actor)


def save_draft(person: Person, d: Draft, *, letter: Letter | None = None) -> Letter:
    if not can(person, "letter.send"):
        raise LetterError("ارسال نامه رسمی برای شما فعال نیست؛ از «ثبت درخواست» استفاده کنید.")
    d = _clean(d)
    with transaction.atomic():
        if letter is not None and (letter.sender_id != person.pk or letter.status != LetterStatus.DRAFT):
            raise LetterError("این نامه دیگر قابل ویرایش نیست.")
        letter = letter or Letter(sender=person)
        letter.subject, letter.body = d.subject, d.body
        letter.confidentiality, letter.urgency = d.confidentiality, d.urgency
        letter.reply_due_at = parse_due(d.reply_due)
        letter.letterhead_id = d.letterhead_id
        letter.sender_position = routing.primary_position(person)
        _refresh_search(letter, person.full_name)
        letter.save()
        _set_recipients(letter, d.to, d.cc, person)
        log_event("letter.draft.saved", actor=person, obj=letter, after={"recipients": len(d.to) + len(d.cc)})
    return letter


def add_file(person: Person, letter: Letter, file_id: int, *, is_scan: bool = False) -> None:
    from core.models import StoredFile

    if not StoredFile.objects.filter(pk=file_id, owner=person, deleted_at__isnull=True).exists():
        raise LetterError("فایل پیوست پیدا نشد.")
    with system_context():
        LetterFile.objects.get_or_create(
            letter=letter, file_id=file_id, defaults={"added_by": person, "is_scan": is_scan}
        )


# --- sending -------------------------------------------------------------------------------------


def send(person: Person, letter: Letter, *, image: str, pin: str, device: str = "") -> Letter:
    """Sign (popup: drawing + PIN), number and send. Recipients are notified without content."""
    if letter.sender_id != person.pk or letter.status != LetterStatus.DRAFT:
        raise LetterError("این نامه قابل ارسال نیست.")
    if not can(person, "letter.send"):
        raise LetterError("ارسال نامه رسمی برای شما فعال نیست.")
    with system_context():
        if not letter.recipients.filter(kind=RecipientKind.TO).exists():
            raise LetterError("دست‌کم یک گیرنده انتخاب کنید.")
    signing.check_image(image)
    signing.confirm_pin(person, pin)  # outside the transaction: a wrong PIN is always counted
    with transaction.atomic(), system_context():
        letter = Letter.objects.select_for_update().get(pk=letter.pk)
        if letter.status != LetterStatus.DRAFT:
            raise LetterError("این نامه قبلاً ارسال شده است.")
        _number(letter)
        _move_letter(letter, LetterStatus.SENT)
        letter.sent_at = timezone.now()
        _refresh_search(letter, person.full_name)
        letter.content_hash = fingerprint(letter)
        letter.signature = signing.store_signature(
            person, "letter", letter.pk, image, device, letter.content_hash
        )
        letter.save()
        _action(letter, person, "sent")
        log_event(
            "letter.sent",
            actor=person,
            obj=letter,
            after={
                "number": letter.number_text,
                "status": letter.status,
                "content_hash": letter.content_hash,
            },
        )
        for row in letter.recipients.select_related("person"):
            notify(row.person, "letter.new", ref=letter)
    return letter


def register_incoming(
    person: Person,
    *,
    external_sender: str,
    external_number: str,
    subject: str,
    summary: str,
    to: list[int],
    cc: list[int],
    scan_file_id: int,
    confidentiality: str = Confidentiality.NORMAL,
    urgency: str = Urgency.NORMAL,
    reply_due: str = "",
) -> Letter:
    """Secretariat: register a paper letter (scan + number) and deliver it to the recipients."""
    if not can(person, "letter.number"):
        raise LetterError("ثبت نامه وارده فقط برای دبیرخانه است.")
    if not external_sender.strip():
        raise LetterError("فرستنده نامه وارده را بنویسید.")
    d = _clean(Draft(subject, summary, to, cc, confidentiality, urgency, reply_due))
    with transaction.atomic(), system_context():
        letter = Letter(
            sender=person,
            kind=LetterKind.INCOMING,
            external_sender=external_sender.strip()[:200],
            external_number=external_number.strip()[:60],
            subject=d.subject,
            body=d.body,
            confidentiality=d.confidentiality,
            urgency=d.urgency,
            reply_due_at=parse_due(d.reply_due),
            sender_position=routing.primary_position(person),
        )
        letter.save()
        _set_recipients(letter, d.to, d.cc, person)
        if not letter.recipients.filter(kind=RecipientKind.TO).exists():
            raise LetterError("دست‌کم یک گیرنده انتخاب کنید.")
        add_file(person, letter, scan_file_id, is_scan=True)
        _number(letter)
        _move_letter(letter, LetterStatus.SENT)
        letter.sent_at = timezone.now()
        _refresh_search(letter, person.full_name)
        letter.content_hash = fingerprint(letter)
        letter.save()
        _action(letter, person, "registered")
        log_event("letter.registered", actor=person, obj=letter, after={"number": letter.number_text})
        for row in letter.recipients.select_related("person"):
            notify(row.person, "letter.new", ref=letter)
    return letter


# --- recipient actions ---------------------------------------------------------------------------


def my_row(person: Person, letter: Letter) -> LetterRecipient | None:
    with system_context():
        rows = list(LetterRecipient.objects.filter(letter=letter, person=person).order_by("id"))
    order: dict[str, int] = {RecipientKind.TO: 0, RecipientKind.CC: 1, RecipientKind.REF: 2}
    return min(rows, key=lambda r: order.get(r.kind, 3)) if rows else None


def mark_seen(person: Person, letter: Letter) -> LetterRecipient | None:
    row = my_row(person, letter)
    if row is None or row.seen_at is not None or letter.status != LetterStatus.SENT:
        return row
    with transaction.atomic(), system_context():
        rows = LetterRecipient.objects.select_for_update().filter(
            letter=letter, person=person, seen_at__isnull=True
        )
        now = timezone.now()
        for r in rows:
            r.seen_at = now
            _move_recipient(r, RecipientStatus.SEEN)
            r.save(update_fields=["seen_at", "status"])
        _action(letter, person, "seen")
        log_event("letter.seen", actor=person, obj=letter, after={"seen_at": now.isoformat()})
    return my_row(person, letter)


def _require_row(person: Person, letter: Letter) -> LetterRecipient:
    row = mark_seen(person, letter)
    if row is None:
        raise LetterError("این نامه برای شما نیست.")
    return row


def reply(person: Person, letter: Letter, *, body: str, image: str, pin: str, device: str = "") -> Letter:
    """A reply is a new signed letter to the original sender (the original row becomes «پاسخ داده شد»)."""
    row = _require_row(person, letter)
    answer = save_draft(
        person,
        Draft(
            subject=f"پاسخ: {letter.subject}"[:250],
            body=body,
            to=[letter.sender_id],
            cc=[],
            confidentiality=letter.confidentiality,
        ),
    )
    with system_context():
        Letter.objects.filter(pk=answer.pk).update(parent=letter)
    answer.refresh_from_db()
    answer = send(person, answer, image=image, pin=pin, device=device)
    with transaction.atomic(), system_context():
        row = LetterRecipient.objects.select_for_update().get(pk=row.pk)
        _move_recipient(row, RecipientStatus.REPLIED)
        row.save(update_fields=["status"])
        _action(letter, person, "replied", to=letter.sender)
        log_event("letter.replied", actor=person, obj=letter, after={"reply": answer.pk})
        notify(letter.sender, "letter.replied", ref=letter)
    return answer


def forward(person: Person, letter: Letter, to_id: int, note: str) -> LetterRecipient:
    """«ارجاع به دیگری» with a note: the other person gets the letter as a referral."""
    row = _require_row(person, letter)
    if not note.strip():
        raise LetterError("برای ارجاع، توضیح بنویسید.")
    targets = _people([to_id])
    if not targets or targets[0].pk == person.pk:
        raise LetterError("گیرنده ارجاع را از فهرست انتخاب کنید.")
    target = targets[0]
    with transaction.atomic(), system_context():
        new_row = LetterRecipient.objects.create(
            letter=letter, person=target, kind=RecipientKind.REF, added_by=person, note=note.strip()[:500]
        )
        row = LetterRecipient.objects.select_for_update().get(pk=row.pk)
        _move_recipient(row, RecipientStatus.FORWARDED)
        row.save(update_fields=["status"])
        _action(letter, person, "forwarded", note=note, to=target)
        log_event("letter.forwarded", actor=person, obj=letter, after={"to": target.pk})
        notify(target, "letter.referred", ref=letter)
    return new_row


def archive(person: Person, letter: Letter) -> None:
    with transaction.atomic(), system_context():
        if letter.sender_id == person.pk and my_row(person, letter) is None:
            Letter.objects.filter(pk=letter.pk).update(sender_archived_at=timezone.now())
        else:
            row = _require_row(person, letter)
            row = LetterRecipient.objects.select_for_update().get(pk=row.pk)
            _move_recipient(row, RecipientStatus.ARCHIVED)
            row.archived_at = timezone.now()
            row.save(update_fields=["status", "archived_at"])
        _action(letter, person, "archived")
        log_event("letter.archived", actor=person, obj=letter, after={"by": person.pk})


def cancel_draft(person: Person, letter: Letter) -> None:
    if letter.sender_id != person.pk:
        raise LetterError("این نامه برای شما نیست.")
    with transaction.atomic(), system_context():
        letter = Letter.objects.select_for_update().get(pk=letter.pk)
        _move_letter(letter, LetterStatus.CANCELLED)
        letter.save(update_fields=["status", "updated_at"])
        log_event("letter.cancelled", actor=person, obj=letter, after={"status": letter.status})


# --- reading -------------------------------------------------------------------------------------


def can_see(person: Person, letter_id: int) -> bool:
    if current_person_id() != person.pk:
        return False
    with connection.cursor() as cur:
        cur.execute("SELECT kh_can_see_letter(%s)", [letter_id])
        row = cur.fetchone()
    return bool(row and row[0])


def get(person: Person, letter_id: int) -> Letter | None:
    if not can_see(person, letter_id):
        return None
    with system_context():
        return (
            Letter.objects.select_related("sender", "sender_position", "letterhead")
            .filter(pk=letter_id)
            .first()
        )


BOXES = (
    ("received", "دریافتی"),
    ("sent", "ارسالی"),
    ("referred", "ارجاع‌شده"),
    ("archived", "بایگانی"),
    ("drafts", "پیش‌نویس"),
)


def box(person: Person, name: str, *, unread_only: bool = False, query: str = "") -> QuerySet[Letter]:
    sent = Q(status=LetterStatus.SENT)
    mine = LetterRecipient.objects.filter(person=person)
    if name == "sent":
        qs = Letter.objects.filter(sent, sender=person, sender_archived_at__isnull=True)
    elif name == "drafts":
        qs = Letter.objects.filter(sender=person, status=LetterStatus.DRAFT)
    elif name == "referred":
        ids = mine.filter(kind=RecipientKind.REF).exclude(status=RecipientStatus.ARCHIVED).values("letter_id")
        qs = Letter.objects.filter(sent, pk__in=ids)
    elif name == "archived":
        ids = mine.filter(status=RecipientStatus.ARCHIVED).values("letter_id")
        qs = Letter.objects.filter(sent).filter(
            Q(pk__in=ids) | Q(sender=person, sender_archived_at__isnull=False)
        )
    else:
        ids = (
            mine.exclude(kind=RecipientKind.REF).exclude(status=RecipientStatus.ARCHIVED).values("letter_id")
        )
        qs = Letter.objects.filter(sent, pk__in=ids)
    if unread_only:
        qs = qs.filter(pk__in=mine.filter(seen_at__isnull=True).values("letter_id"))
    if query.strip():
        qs = qs.filter(search_text__contains=search_key(query))
    return qs.order_by("-sent_at", "-id")


def with_senders(rows: list[Letter]) -> list[Letter]:
    """Attach sender cards through the trusted directory: the persons RLS policy hides colleagues
    outside one's scope, and a JOIN to persons would silently drop their letters from a box."""
    from chat.services import directory

    people = directory(r.sender_id for r in rows)
    for r in rows:
        if r.sender_id in people:
            r.sender = people[r.sender_id]
    return rows


def unread_count(person: Person) -> int:
    return LetterRecipient.objects.filter(
        person=person, seen_at__isnull=True, letter__status=LetterStatus.SENT
    ).count()


def search_archive(person: Person, query: str, date_from: str = "", date_to: str = "") -> QuerySet[Letter]:
    """Search number, subject, sender and date over every letter the person may read (RLS)."""
    if current_person_id() != person.pk:
        return Letter.objects.none()
    visible = RawSQL("kh_can_see_letter(letters.id)", [], output_field=BooleanField())
    qs = Letter.objects.annotate(visible=visible).filter(status=LetterStatus.SENT, visible=True)
    if query.strip():
        qs = qs.filter(search_text__contains=search_key(query))
    for raw, op in ((date_from, "gte"), (date_to, "lt")):
        if raw.strip():
            day = parse_user_date(raw)
            if op == "lt":
                day += timedelta(days=1)
            qs = qs.filter(**{f"sent_at__date__{op}": day})
    return qs.order_by("-sent_at")[:200]


def recipients_view(letter: Letter) -> list[dict[str, Any]]:
    """Who saw it and when (shown to the sender and the readers of the letter)."""
    from chat.services import directory

    with system_context():
        rows = list(letter.recipients.order_by("kind", "id"))
    names = directory([r.person_id for r in rows] + [r.added_by_id for r in rows if r.added_by_id])
    return [
        {
            "row": r,
            "name": names[r.person_id].full_name if r.person_id in names else "",
            "by": names[r.added_by_id].full_name if r.added_by_id in names else "",
        }
        for r in rows
    ]


def history(letter: Letter) -> list[LetterAction]:
    with system_context():
        return list(letter.actions.select_related("actor", "to_person").order_by("at", "id"))


def files_of(letter: Letter) -> list[LetterFile]:
    with system_context():
        return list(letter.files.select_related("file").order_by("id"))
