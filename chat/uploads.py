"""Resumable chat uploads: start -> chunks (at the server's offset) -> one message with the file.

A dropped connection loses nothing: the client asks for `received` and continues from there. The
finished bytes go through chat.media.prepare (type, size, length, re-encode) and core.files.store_upload.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from chat import media, services
from chat.models import ChatUpload, MessageFile, MessageKind
from core.config import get_int
from core.files import FileRejectedError, store_upload
from core.models import FileKind, StoredFile
from core.rls import system_context
from identity.models import Person

KIND_TO_MESSAGE: dict[str, str] = {
    FileKind.PHOTO: MessageKind.IMAGE,
    FileKind.VIDEO: MessageKind.VIDEO,
    FileKind.VOICE: MessageKind.VOICE,
    FileKind.DOC: MessageKind.FILE,
}
MAX_CHUNK = 1024 * 1024


def _part(upload: ChatUpload) -> Path:
    folder = Path(settings.CHAT_UPLOAD_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{upload.pk.hex}.part"


def _max_bytes(kind: str) -> int:
    return int(media.limits().get(kind, {}).get("max_mb", 10)) * 1024 * 1024


def storage_used() -> int:
    with system_context():
        total = StoredFile.objects.filter(deleted_at__isnull=True).aggregate(n=Sum("size_bytes"))["n"]
    return int(total or 0)


def start(
    person: Person, room_key: str, kind: str, size: int, name: str, client_uuid: str, caption: str = ""
) -> ChatUpload:
    upload_id = uuid.UUID(str(client_uuid))
    old = ChatUpload.objects.filter(pk=upload_id).first()
    if old is not None:
        if old.person_id != person.pk:
            raise services.ChatError("شناسه ارسال تکراری است.")
        return old
    if kind not in KIND_TO_MESSAGE:
        raise services.ChatError("نوع فایل نامعتبر است.")
    room = services.get_room(person, room_key)
    if not services.can_post(room):
        raise services.ChatError("در این گفتگو اجازه ارسال ندارید.")
    if size <= 0:
        raise services.ChatError("فایل خالی است.")
    if size > _max_bytes(kind):
        mb = media.limits().get(kind, {}).get("max_mb", 10)
        raise services.ChatError(f"حجم فایل بیشتر از {mb} مگابایت است.")
    if storage_used() + size > get_int("media.storage_cap_gb") * 1024**3:
        raise services.ChatError("فضای ذخیره رسانه پر است؛ به ادمین خبر دهید.")
    return ChatUpload.objects.create(
        id=upload_id,
        person=person,
        room=room.key,
        kind=kind,
        size=size,
        name=(name or "")[:255],
        caption=(caption or "")[:500],
    )


def put_chunk(person: Person, upload_id: uuid.UUID, offset: int, data: bytes) -> ChatUpload:
    """Append a chunk if it starts where the server stands; otherwise just report the offset."""
    upload = ChatUpload.objects.filter(pk=upload_id, person=person).first()
    if upload is None:
        raise services.ChatError("ارسال پیدا نشد.")
    if upload.message_id or offset != upload.received or not data:
        return upload
    if len(data) > MAX_CHUNK or upload.received + len(data) > upload.size:
        raise services.ChatError("حجم فایل با اعلام اولیه نمی‌خواند.")
    with _part(upload).open("ab") as fh:
        fh.write(data)
    upload.received += len(data)
    upload.save(update_fields=["received", "updated_at"])
    if upload.received == upload.size:
        finish(person, upload)
    return upload


def finish(person: Person, upload: ChatUpload) -> Any:
    part = _part(upload)
    try:
        data = part.read_bytes()
        try:
            clean = media.prepare(data, upload.kind)
            with transaction.atomic():
                record = store_upload(
                    owner=person, data=clean, kind=upload.kind, purpose="chat", original_name=upload.name
                )
                msg, created = services.send(
                    person,
                    upload.room,
                    upload.caption,
                    upload.pk,
                    kind=KIND_TO_MESSAGE[upload.kind],
                )
                if created:
                    MessageFile.objects.create(message=msg, file=record, duration_seconds=record.duration_sec)
                upload.message = msg
                upload.save(update_fields=["message", "updated_at"])
        except FileRejectedError as exc:
            raise services.ChatError(str(exc)) from exc
    finally:
        part.unlink(missing_ok=True)
    if created:
        from chat.consumers import broadcast

        transaction.on_commit(lambda: broadcast(msg.pk))
    return msg


def files_of(message_ids: list[int]) -> dict[int, list[MessageFile]]:
    out: dict[int, list[MessageFile]] = {}
    for mf in MessageFile.objects.filter(message_id__in=message_ids).select_related("file").order_by("id"):
        out.setdefault(mf.message_id, []).append(mf)
    return out
