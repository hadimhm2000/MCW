"""Letters pages (map 10). Logic lives in letters.services."""

from __future__ import annotations

from typing import Any

from django.contrib import messages as flash
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from core.files import FileRejectedError, store_upload
from core.models import FileKind
from core.permissions import require_login, require_permission
from core.recordviews import LETTER as LETTER_VIEW
from core.recordviews import record_view
from core.rls import system_context
from forms.library import FormError
from forms.models import Letterhead
from identity.models import Person
from letters import services
from letters.models import Confidentiality, Letter, LetterStatus, Urgency
from org.access import can
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _ids(request: HttpRequest, name: str) -> list[int]:
    return [int(x) for x in request.POST.getlist(name) if x.isdigit()]


def _not_found(request: HttpRequest) -> HttpResponse:
    return render(request, "chat/not_found.html", {"nav": "me"}, status=404)


def _base(person: Person) -> dict[str, Any]:
    return {"nav": "me", **header_context(person)}


@require_login
@require_GET
def inbox(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    name = request.GET.get("box", "received")
    if name not in dict(services.BOXES):
        name = "received"
    unread = request.GET.get("unread") == "1"
    rows = services.with_senders(
        list(services.box(person, name, unread_only=unread, query=request.GET.get("q", ""))[:200])
    )
    return render(
        request,
        "letters/inbox.html",
        {
            "rows": rows,
            "box": name,
            "boxes": services.BOXES,
            "unread_only": unread,
            "q": request.GET.get("q", ""),
            "can_send": can(person, "letter.send"),
            "can_register": can(person, "letter.number"),
            **_base(person),
        },
    )


def _draft_from_post(request: HttpRequest) -> services.Draft:
    lh = request.POST.get("letterhead", "")
    return services.Draft(
        subject=request.POST.get("subject", ""),
        body=request.POST.get("body", ""),
        to=_ids(request, "to"),
        cc=_ids(request, "cc"),
        confidentiality=request.POST.get("confidentiality", Confidentiality.NORMAL),
        urgency=request.POST.get("urgency", Urgency.NORMAL),
        reply_due=request.POST.get("reply_due", ""),
        letterhead_id=int(lh) if lh.isdigit() else None,
    )


def _compose_context(person: Person, letter: Letter | None) -> dict[str, Any]:
    with system_context():
        heads = list(Letterhead.objects.filter(active=True).order_by("-is_default", "name"))
    return {
        "letter": letter,
        "recipients": services.recipients_view(letter) if letter else [],
        "files": services.files_of(letter) if letter else [],
        "letterheads": heads,
        "confidentiality": Confidentiality.choices,
        "urgency": Urgency.choices,
        **_base(person),
    }


@require_permission("letter.send")
def compose(request: HttpRequest, letter_id: int | None = None) -> HttpResponse:
    person = _person(request)
    letter = None
    if letter_id is not None:
        letter = services.get(person, letter_id)
        if letter is None or letter.sender_id != person.pk or letter.status != LetterStatus.DRAFT:
            return _not_found(request)
    if request.method == "POST":
        try:
            if letter is not None and not (_ids(request, "to") or _ids(request, "cc")):
                # keep the recipients already chosen when the form only changes the text
                rows = services.recipients_view(letter)
                to = [r["row"].person_id for r in rows if r["row"].kind == "to"]
                cc = [r["row"].person_id for r in rows if r["row"].kind == "cc"]
                draft = _draft_from_post(request)
                draft.to, draft.cc = to, cc
            else:
                draft = _draft_from_post(request)
            letter = services.save_draft(person, draft, letter=letter)
            for upload in request.FILES.getlist("attachment"):
                record = store_upload(
                    owner=person,
                    data=upload.read(),
                    kind=FileKind.DOC,
                    purpose="letter",
                    original_name=upload.name or "",
                )
                services.add_file(person, letter, record.pk)
            if request.POST.get("then") == "sign":
                # «امضا و ارسال» saves the text and the chosen files first, then opens the signature
                return redirect(reverse("letter_edit", args=[letter.pk]) + "?sign=1")
            flash.success(request, "پیش‌نویس ذخیره شد.")
            return redirect("letter_edit", letter_id=letter.pk)
        except (services.LetterError, FileRejectedError) as exc:
            flash.error(request, str(exc))
    context = _compose_context(person, letter)
    context["open_sign"] = letter is not None and request.GET.get("sign") == "1"
    return render(request, "letters/compose.html", context)


@require_permission("letter.send")
@require_POST
def send(request: HttpRequest, letter_id: int) -> HttpResponse:
    person = _person(request)
    letter = services.get(person, letter_id)
    if letter is None:
        return _not_found(request)
    try:
        letter = services.send(
            person,
            letter,
            image=request.POST.get("signature", ""),
            pin=request.POST.get("pin", ""),
            device=request.headers.get("User-Agent", "")[:200],
        )
        flash.success(request, f"نامه با شماره {letter.number_text} ارسال شد.")
        return redirect("letter_view", letter_id=letter.pk)
    except (services.LetterError, FormError) as exc:
        flash.error(request, str(exc))
        return redirect("letter_edit", letter_id=letter_id)


@require_login
@require_GET
def view(request: HttpRequest, letter_id: int) -> HttpResponse:
    person = _person(request)
    letter = services.get(person, letter_id)
    if letter is None:
        return _not_found(request)
    if letter.status == LetterStatus.DRAFT and letter.sender_id == person.pk:
        return redirect("letter_edit", letter_id=letter.pk)
    row = services.mark_seen(person, letter)  # «دیدم» is recorded when the recipient opens it
    if letter.sender_id != person.pk:
        record_view(person, LETTER_VIEW, letter.pk)
    from forms import printing

    return render(
        request,
        "letters/view.html",
        {
            "letter": letter,
            "row": row,
            "is_sender": letter.sender_id == person.pk,
            "recipients": services.recipients_view(letter),
            "history": services.history(letter),
            "files": services.files_of(letter),
            "can_reply": row is not None and can(person, "letter.send"),
            "can_print": printing.can_print(person, "letter", letter.pk),
            "verified": services.fingerprint(letter) == letter.content_hash,
            **_base(person),
        },
    )


@require_login
@require_POST
def act(request: HttpRequest, letter_id: int, action: str) -> HttpResponse:
    person = _person(request)
    letter = services.get(person, letter_id)
    if letter is None or (letter.status == LetterStatus.DRAFT and action != "cancel"):
        return _not_found(request)
    try:
        if action == "forward":
            to = request.POST.get("to", "")
            services.forward(person, letter, int(to) if to.isdigit() else 0, request.POST.get("note", ""))
            flash.success(request, "ارجاع شد.")
        elif action == "archive":
            services.archive(person, letter)
            flash.success(request, "بایگانی شد.")
        elif action == "reply":
            answer = services.reply(
                person,
                letter,
                body=request.POST.get("body", ""),
                image=request.POST.get("signature", ""),
                pin=request.POST.get("pin", ""),
                device=request.headers.get("User-Agent", "")[:200],
            )
            flash.success(request, f"پاسخ با شماره {answer.number_text} ارسال شد.")
        elif action == "cancel":
            services.cancel_draft(person, letter)
            flash.success(request, "پیش‌نویس لغو شد.")
            return redirect("letters_inbox")
        elif action == "print":
            from forms import printing

            entry = printing.request_print(
                person, "letter", letter.pk, base_url=request.build_absolute_uri("/")
            )
            return redirect("print_status", log_id=entry.pk)
        else:
            return _not_found(request)
    except (services.LetterError, FormError) as exc:
        flash.error(request, str(exc))
    return redirect("letter_view", letter_id=letter_id)


@require_permission("letter.number")
def register_incoming(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        scan = request.FILES.get("scan")
        try:
            if scan is None:
                raise services.LetterError("اسکن نامه را بارگذاری کنید.")
            record = store_upload(
                owner=person,
                data=scan.read(),
                kind=FileKind.DOC,
                purpose="letter_scan",
                original_name=scan.name or "",
            )
            letter = services.register_incoming(
                person,
                external_sender=request.POST.get("external_sender", ""),
                external_number=request.POST.get("external_number", ""),
                subject=request.POST.get("subject", ""),
                summary=request.POST.get("summary", ""),
                to=_ids(request, "to"),
                cc=_ids(request, "cc"),
                scan_file_id=record.pk,
                confidentiality=request.POST.get("confidentiality", Confidentiality.NORMAL),
                urgency=request.POST.get("urgency", Urgency.NORMAL),
                reply_due=request.POST.get("reply_due", ""),
            )
            flash.success(request, f"نامه وارده با شماره {letter.number_text} ثبت شد.")
            return redirect("letter_view", letter_id=letter.pk)
        except (services.LetterError, FileRejectedError) as exc:
            flash.error(request, str(exc))
    return render(
        request,
        "letters/register.html",
        {"confidentiality": Confidentiality.choices, "urgency": Urgency.choices, **_base(person)},
    )


@require_login
@require_GET
def search(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    rows: list[Letter] = []
    error = ""
    q, date_from, date_to = (request.GET.get(k, "") for k in ("q", "from", "to"))
    if q or date_from or date_to:
        try:
            rows = services.with_senders(list(services.search_archive(person, q, date_from, date_to)))
        except ValueError as exc:
            error = str(exc)
    return render(
        request,
        "letters/search.html",
        {"rows": rows, "q": q, "from": date_from, "to": date_to, "error": error, **_base(person)},
    )
