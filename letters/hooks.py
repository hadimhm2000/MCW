"""Registrations of the letters app: escalation source, dashboard feed, print target, file access."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from core.rls import system_context


def _deadline_items(now: datetime) -> Iterable[Any]:
    from letters.models import LetterRecipient, LetterStatus, RecipientKind
    from letters.services import OPEN_FOR_REPLY
    from shift.escalation import Item
    from work import routing

    rows = LetterRecipient.objects.filter(
        kind=RecipientKind.TO,
        status__in=OPEN_FOR_REPLY,
        letter__status=LetterStatus.SENT,
        letter__reply_due_at__isnull=False,
    ).select_related("letter", "person")
    for row in rows:
        due = row.letter.reply_due_at
        if due is None:
            continue
        supervisor = routing.first_person(routing.supervisor_of(row.person))
        yield Item("letters.recipient", row.pk, row.letter, due, row.person, supervisor, row.letter.urgency)


def _deadline_open_ids() -> set[int]:
    from letters.models import LetterRecipient, LetterStatus, RecipientKind
    from letters.services import OPEN_FOR_REPLY

    return set(
        LetterRecipient.objects.filter(
            kind=RecipientKind.TO,
            status__in=OPEN_FOR_REPLY,
            letter__status=LetterStatus.SENT,
            letter__reply_due_at__isnull=False,
        ).values_list("pk", flat=True)
    )


def _source() -> Any:
    from shift.escalation import Source
    from shift.models import DelayKind

    return Source("letters.recipient", DelayKind.LETTER_LATE, _deadline_items, _deadline_open_ids)


def letters_feed(person: Any) -> Any:
    from core import feeds
    from letters import services

    items = [
        feeds.FeedItem(
            title=letter.subject,
            subtitle=f"{letter.number_text} · {letter.external_sender or letter.sender.full_name}",
            url=f"/letters/{letter.pk}/",
            unread=1,
        )
        for letter in services.with_senders(list(services.box(person, "received", unread_only=True)[:5]))
    ]
    return feeds.Feed(items=items, unread=services.unread_count(person), available=True)


def _printable(person: Any, letter_id: int) -> Any:
    from letters import services
    from letters.models import LetterStatus

    letter = services.get(person, letter_id)
    if letter is None or letter.status != LetterStatus.SENT:
        return None
    # The reader may see the letter; its signature, sender and sender's post are read as the system
    # (RLS hides another person's signature row, which made the letter page fail for recipients).
    with system_context():
        return _build_printable(letter)


def _build_printable(letter: Any) -> Any:
    from forms.hooks import _image_uri
    from forms.printing import Printable
    from letters import services

    rows = services.recipients_view(letter)
    to = "، ".join(r["name"] for r in rows if r["row"].kind == "to")
    cc = "، ".join(r["name"] for r in rows if r["row"].kind == "cc")
    signatures = []
    if letter.signature is not None:
        signatures.append(
            {
                "role": "فرستنده",
                "name": letter.sender.full_name,
                "at": letter.signature.signed_at,
                "image": _image_uri(letter.signature.image_file),
            }
        )
    head = [{"html": f"گیرنده: {to}" + (f" · رونوشت: {cc}" if cc else "")}]
    if letter.external_sender:
        head.insert(0, {"html": f"فرستنده: {letter.external_sender} · شماره نامه: {letter.external_number}"})
    return Printable(
        title=letter.subject,
        number=letter.number_text,
        date=letter.sent_at,
        unit_id=letter.sender_position.unit_id if letter.sender_position else None,
        person_name=letter.sender.full_name,
        person_meta=letter.sender_position.title if letter.sender_position else "",
        rows=[*head, {"html": letter.body}],
        signatures=signatures,
        content_hash=letter.content_hash,
    )


def _verify(letter_id: int) -> tuple[bool, str, str, Any]:
    from letters import services
    from letters.models import Letter, LetterStatus

    letter = Letter.objects.filter(pk=letter_id).first()
    if letter is None:
        return False, "", "", None
    valid = letter.status == LetterStatus.SENT and services.fingerprint(letter) == letter.content_hash
    return valid, letter.subject, letter.number_text, letter.sent_at


def register() -> None:
    from core import feeds
    from forms.printing import register_target
    from shift.escalation import register_source

    register_source("letter_deadline", _source)
    feeds.register("letters", letters_feed)
    register_target("letter", _printable, _verify)
