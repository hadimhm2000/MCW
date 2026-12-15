"""Messenger pages (docs/ui/messenger.html). Live updates come over the WebSocket; every action also
works as a plain form post, so the page keeps working when the socket is down."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

from django.contrib import messages as flash
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from chat import media, services
from chat.models import Channel, ChannelKind, MemberRole, Space
from core.permissions import require_permission
from identity.models import Person
from work.views import header_context

PERM = "message.send"
MUTE_CHOICES = {"1h": timedelta(hours=1), "8h": timedelta(hours=8), "1d": timedelta(days=1)}


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _after_commit_broadcast(message_id: int) -> None:
    from chat.consumers import broadcast

    transaction.on_commit(lambda: broadcast(message_id))


def _back(room_key: str, thread: str | int | None = None) -> HttpResponse:
    url = f"/chat/{room_key}/"
    return redirect(f"{url}?thread={thread}" if thread else url)


def _context(person: Person, room: services.Room | None, request: HttpRequest) -> dict[str, Any]:
    side = services.sidebar(person)
    ctx: dict[str, Any] = {
        "side": side,
        "room": room,
        "nav": "messages",
        "emojis": services.EMOJIS,
        "can_create_space": services.can_create_space(person),
        "dnd": services.dnd_until(person),
        **header_context(person),
    }
    if room is None:
        return ctx
    rows = services.history(person, room, before_id=_int(request.GET.get("before")))
    ids = [m.pk for m in rows]
    reactions = services.reactions_of(ids)
    from chat.uploads import files_of

    files = files_of(ids)
    quotes = services.quotes_of(rows)
    lines: dict[int, str] = {}
    for m in rows:
        if m.sender_id not in lines:
            lines[m.sender_id] = sender_line(m.sender)
        m.sender_line = lines[m.sender_id]  # type: ignore[attr-defined]
        m.reaction_list = reactions.get(m.pk, [])  # type: ignore[attr-defined]
        m.file_list = files.get(m.pk, [])  # type: ignore[attr-defined]
        m.quote = quotes.get(m.pk)  # type: ignore[attr-defined]
    thread_root: Any = None
    thread_rows: list[Any] = []
    tid = _int(request.GET.get("thread"))
    if tid:
        try:
            thread_root, thread_rows = services.thread(person, tid)
        except services.ChatError:
            thread_root = None
    space = room.channel.space if room.channel is not None else None
    supervisor = ""
    if room.channel is not None:
        services.refresh_observer(room.channel)
        supervisor = services.observer_label(room.channel)
    if room.is_manager:
        from org.models import Unit

        ctx["units"] = Unit.objects.filter(status="active", deleted_at__isnull=True).order_by("name")
        ctx["roles"] = [(v, lbl) for v, lbl in MemberRole.choices if v != MemberRole.OWNER]
    ctx.update(
        {
            "chat_messages": rows,
            "last_id": ids[-1] if ids else 0,
            "members": (panel := services.members_panel(room)),
            "member_total": sum(len(v) for v in panel.values()),
            "can_post": services.can_post(room),
            "space": space,
            "thread_root": thread_root,
            "thread_rows": thread_rows,
            "pins": services.pinned(room),
            "limits_note": media.limits_note(),
            "limits_json": json.dumps(media.limits()),
            "supervisor": supervisor,
            "space_owner": services.directory([space.owner_id]).get(space.owner_id) if space else None,
            "new_uuid": uuid.uuid4(),
            "muted": room.member.muted_until
            if room.member and room.member.muted_until and room.member.muted_until > timezone.now()
            else None,
        }
    )
    services.mark_read(person, room.key)
    return ctx


def sender_line(person: Person) -> str:
    """«پست · شیفت» under a name, as in the design."""
    from work import routing

    with services._system():
        row = routing.primary_row(person)
        parts = [row.position.title] if row else []
        if person.shift is not None:
            parts.append(f"شیفت {person.shift.name}")
    return " · ".join(parts)


def _int(raw: str | None) -> int | None:
    return int(raw) if raw and raw.isdigit() else None


@require_permission(PERM)
@require_GET
def chat_home(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    return render(request, "chat/messenger.html", _context(person, None, request))


@require_permission(PERM)
@require_GET
def chat_room(request: HttpRequest, room_key: str) -> HttpResponse:
    person = _person(request)
    try:
        room = services.get_room(person, room_key)
    except services.ChatError:
        return render(request, "chat/not_found.html", {"nav": "messages"}, status=404)
    return render(request, "chat/messenger.html", _context(person, room, request))


@require_permission(PERM)
@require_POST
def chat_send(request: HttpRequest, room_key: str) -> HttpResponse:
    person = _person(request)
    parent = _int(request.POST.get("parent"))
    try:
        msg, created = services.send(
            person,
            room_key,
            request.POST.get("body", ""),
            request.POST.get("client_uuid") or uuid.uuid4(),
            parent_id=parent,
            urgent=bool(request.POST.get("urgent")),
        )
        if created:
            _after_commit_broadcast(msg.pk)
    except (services.ChatError, ValueError) as exc:
        flash.error(request, str(exc) if isinstance(exc, services.ChatError) else "درخواست نامعتبر است.")
    return _back(room_key, parent)


@require_permission(PERM)
@require_POST
def chat_message_action(request: HttpRequest, message_id: int, action: str) -> HttpResponse:
    person = _person(request)
    room_key = request.POST.get("room", "")
    try:
        if action == "edit":
            services.edit(person, message_id, request.POST.get("body", ""))
        elif action == "delete":
            services.delete(person, message_id)
        elif action == "react":
            services.react(person, message_id, request.POST.get("emoji", ""))
        elif action in ("pin", "unpin"):
            services.pin(person, message_id, on=action == "pin")
        else:
            flash.error(request, "درخواست نامعتبر است.")
    except services.ChatError as exc:
        flash.error(request, str(exc))
    return _back(room_key, request.POST.get("thread"))


@require_permission(PERM)
@require_GET
def chat_search(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    query = request.GET.get("q", "")
    room = None
    if request.GET.get("room"):
        try:
            room = services.get_room(person, request.GET["room"])
        except services.ChatError:
            room = None
    results = list(services.search(person, query, room))
    return render(
        request,
        "chat/search.html",
        {"q": query, "results": results, "room": room, "nav": "messages", **header_context(person)},
    )


@require_permission(PERM)
@require_GET
def chat_since(request: HttpRequest) -> JsonResponse:
    """Polling fallback for missed messages (same data the socket sends on «sync»)."""
    person = _person(request)
    rows = services.since(person, _int(request.GET.get("since")) or 0)
    return JsonResponse({"messages": [services.as_payload(m) for m in rows]})


@require_permission(PERM)
@require_POST
def chat_dm(request: HttpRequest, person_id: int) -> HttpResponse:
    person = _person(request)
    other = services.directory([person_id]).get(person_id)
    if other is None:
        flash.error(request, "این همکار را نمی‌شود انتخاب کرد.")
        return redirect("/chat/")
    try:
        conv = services.open_dm(person, other)
    except services.ChatError as exc:
        flash.error(request, str(exc))
        return redirect("/chat/")
    return redirect(f"/chat/v{conv.pk}/")


@require_permission(PERM)
@require_GET
def chat_dm_search(request: HttpRequest) -> HttpResponse:
    """«پیام جدید»: people found by name as the user types; a tap opens the two-person chat."""
    from identity.people import search_people

    query = request.GET.get("q", "").strip()
    me = _person(request).pk
    results = [c for c in search_people(query, limit=15) if c.id != me] if query else []
    return render(request, "chat/_dm_results.html", {"results": results, "query": query})


@require_permission(PERM)
def chat_new_group(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
        people = list(services.directory(ids).values())
        try:
            conv = services.create_group(person, request.POST.get("title", ""), people)
        except services.ChatError as exc:
            flash.error(request, str(exc))
        else:
            return redirect(f"/chat/v{conv.pk}/")
    return render(request, "chat/new_group.html", {"nav": "messages", **header_context(person)})


@require_permission(PERM)
@require_POST
def chat_new_space(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    try:
        space = services.create_space(person, request.POST.get("name", ""))
    except services.ChatError as exc:
        flash.error(request, str(exc))
        return redirect("/chat/")
    return redirect(f"/chat/?space={space.pk}")


@require_permission(PERM)
@require_POST
def chat_new_channel(request: HttpRequest, space_id: int) -> HttpResponse:
    person = _person(request)
    space = Space.objects.filter(pk=space_id, deleted_at__isnull=True).first()
    if space is None:
        flash.error(request, "فضا پیدا نشد.")
        return redirect("/chat/")
    kind = ChannelKind.ANNOUNCE_ONLY if request.POST.get("announce_only") else ChannelKind.TEXT
    try:
        channel: Channel = services.create_channel(
            person,
            space,
            request.POST.get("name", ""),
            kind=kind,
            description=request.POST.get("description", ""),
        )
    except services.ChatError as exc:
        flash.error(request, str(exc))
        return redirect("/chat/")
    return redirect(f"/chat/c{channel.pk}/")


@require_permission(PERM)
@require_POST
def chat_mute(request: HttpRequest, room_key: str) -> HttpResponse:
    person = _person(request)
    span = MUTE_CHOICES.get(request.POST.get("for", ""))
    try:
        services.set_mute(person, room_key, timezone.now() + span if span else None)
    except services.ChatError as exc:
        flash.error(request, str(exc))
    return _back(room_key)


@require_permission(PERM)
@require_POST
def chat_dnd(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    span = MUTE_CHOICES.get(request.POST.get("for", ""))
    services.set_dnd(person, timezone.now() + span if span else None)
    back = request.POST.get("room", "")
    return _back(back) if back else redirect("/chat/")


def _channel(person: Person, room_key: str) -> Channel:
    room = services.get_room(person, room_key)
    if room.channel is None:
        raise services.ChatError(services.NOT_FOUND)
    return room.channel


@require_permission(PERM)
@require_POST
def chat_members(request: HttpRequest, room_key: str) -> HttpResponse:
    """Owner/admin: add people (picked or a whole unit) with a role, or remove a member."""
    person = _person(request)
    try:
        channel = _channel(person, room_key)
        action = request.POST.get("action")
        role = request.POST.get("role", MemberRole.MEMBER)
        if action == "remove":
            pid = _int(request.POST.get("person")) or 0
            target = services.directory([pid]).get(pid)
            if target is not None:
                services.remove_channel_member(person, channel, target)
        elif action == "add":
            ids = [int(x) for x in request.POST.getlist("people") if x.isdigit()]
            for target in services.directory(ids).values():
                if target.is_active:
                    services.add_channel_member(person, channel, target, role)
            unit_id = _int(request.POST.get("unit"))
            if unit_id:
                services.add_unit(person, channel, unit_id, role)
            flash.success(request, "اعضا به‌روز شد.")
    except services.ChatError as exc:
        flash.error(request, str(exc))
    return _back(room_key)


@require_permission(PERM)
@require_POST
def chat_invite(request: HttpRequest, room_key: str) -> HttpResponse:
    from identity import mfa

    person = _person(request)
    try:
        channel = _channel(person, room_key)
        created = services.channel_invite(person, channel)
    except services.ChatError as exc:
        flash.error(request, str(exc))
        return _back(room_key)
    url = request.build_absolute_uri(f"/i/{created.token}/")
    return render(
        request,
        "chat/invite.html",
        {"channel": channel, "url": url, "qr": mfa.qr_svg(url), "nav": "messages", **header_context(person)},
    )


@require_permission(PERM)
@require_POST
def chat_archive(request: HttpRequest, room_key: str) -> HttpResponse:
    person = _person(request)
    try:
        services.archive_channel(person, _channel(person, room_key))
    except services.ChatError as exc:
        flash.error(request, str(exc))
    return _back(room_key)


# --- media uploads (step 3.3) -----------------------------------------------------------------


def _upload_json(upload: Any) -> JsonResponse:
    return JsonResponse(
        {"id": str(upload.pk), "received": upload.received, "size": upload.size, "message": upload.message_id}
    )


@require_permission(PERM)
@require_POST
def chat_upload_start(request: HttpRequest, room_key: str) -> JsonResponse:
    from chat import uploads

    person = _person(request)
    try:
        upload = uploads.start(
            person,
            room_key,
            request.POST.get("kind", ""),
            _int(request.POST.get("size")) or 0,
            request.POST.get("name", ""),
            request.POST.get("client_uuid", ""),
            request.POST.get("caption", ""),
        )
    except services.ChatError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except ValueError:
        return JsonResponse({"error": "درخواست نامعتبر است."}, status=400)
    return _upload_json(upload)


@require_permission(PERM)
def chat_upload_chunk(request: HttpRequest, upload_id: uuid.UUID) -> JsonResponse:
    """GET: where to continue. POST (raw body): one chunk at ?offset=."""
    from chat import uploads
    from chat.models import ChatUpload

    person = _person(request)
    if request.method == "GET":
        upload = ChatUpload.objects.filter(pk=upload_id, person=person).first()
        if upload is None:
            return JsonResponse({"error": "ارسال پیدا نشد."}, status=404)
        return _upload_json(upload)
    if request.method != "POST":
        return JsonResponse({"error": "درخواست نامعتبر است."}, status=405)
    try:
        upload = uploads.put_chunk(person, upload_id, _int(request.GET.get("offset")) or 0, request.body)
    except services.ChatError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return _upload_json(upload)
