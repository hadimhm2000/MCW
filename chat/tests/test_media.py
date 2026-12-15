"""Step 3.3: chat media limits, wrong type, corrupted file, re-encoding, resume and retention."""

from __future__ import annotations

import io
import shutil
import subprocess
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone
from PIL import Image

from chat import media, services, uploads
from chat.models import MessageFile, MessageKind
from chat.tasks import expire_media
from core.config import set_setting
from core.files import can_read_file

pytestmark = pytest.mark.django_db
needs_ffmpeg = pytest.mark.skipif(not media.ffmpeg_available(), reason="ffmpeg is not installed")


@pytest.fixture(autouse=True)
def _upload_dir(settings, tmp_path):
    settings.CHAT_UPLOAD_DIR = tmp_path / "parts"


def _send(person, room, data: bytes, kind: str, name: str = "f", chunk: int = 300_000):
    cu = str(uuid.uuid4())
    up = uploads.start(person, room, kind, len(data), name, cu)
    while up.received < up.size and not up.message_id:
        up = uploads.put_chunk(person, up.pk, up.received, data[up.received : up.received + chunk])
    return up


def _ffmpeg(tmp_path: Path, args: list[str], name: str) -> bytes:
    out = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(out)], check=True)  # noqa: S603,S607
    return out.read_bytes()


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 50, 50)).save(buf, format="PNG")
    return buf.getvalue()


def test_limits_note_matches_design():
    assert (
        media.limits_note() == "ویدیو تا ۳۰ ثانیه · ویس تا ۳ دقیقه · عکس تا ۱۰ مگابایت · فایل تا ۱۰ مگابایت"
    )


def test_oversize_is_refused_before_upload(chat):
    with pytest.raises(services.ChatError, match="مگابایت"):
        uploads.start(chat["worker"], chat["room"], "photo", 11 * 1024 * 1024, "big.jpg", str(uuid.uuid4()))
    set_setting("media.limits", {**media.limits(), "photo": {"max_mb": 1}}, actor=None)
    with pytest.raises(services.ChatError):
        uploads.start(chat["worker"], chat["room"], "photo", 2 * 1024 * 1024, "a.jpg", str(uuid.uuid4()))


def test_wrong_type_is_refused(chat):
    with pytest.raises(services.ChatError, match="پذیرفته نمی‌شود"):
        _send(chat["worker"], chat["room"], b"#!/bin/sh\necho hi\n" * 10, "doc", "x.sh")
    assert not MessageFile.objects.exists()


@needs_ffmpeg
def test_corrupted_video_is_refused(chat):
    fake = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x13\x37" * 5000
    with pytest.raises(services.ChatError, match="خراب"):
        _send(chat["worker"], chat["room"], fake, "video", "broken.mp4")


@needs_ffmpeg
def test_voice_resumes_and_is_reencoded(chat, tmp_path):
    raw = _ffmpeg(
        tmp_path, ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "libopus"], "v.webm"
    )
    cu = str(uuid.uuid4())
    up = uploads.start(chat["worker"], chat["room"], "voice", len(raw), "voice.webm", cu)
    up = uploads.put_chunk(chat["worker"], up.pk, 0, raw[:1000])
    # a chunk at the wrong offset (a resend after a drop) changes nothing and reports where to continue
    up = uploads.put_chunk(chat["worker"], up.pk, 0, raw[:1000])
    assert up.received == 1000
    again = uploads.start(chat["worker"], chat["room"], "voice", len(raw), "voice.webm", cu)
    assert again.received == 1000  # resume after a reconnect
    up = uploads.put_chunk(chat["worker"], up.pk, 1000, raw[1000:])
    mf = MessageFile.objects.get(message_id=up.message_id)
    assert mf.message.kind == MessageKind.VOICE and mf.file.mime == "audio/mp4"  # AAC plays on iPhone too
    assert mf.duration_seconds == 3


@needs_ffmpeg
def test_too_long_video_is_refused(chat, tmp_path):
    raw = _ffmpeg(
        tmp_path,
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=35:size=64x48:rate=5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
        ],
        "long.mp4",
    )
    with pytest.raises(services.ChatError, match="ثانیه"):
        _send(chat["worker"], chat["room"], raw, "video", "long.mp4")


def test_photo_visible_to_members_only(chat):
    up = _send(chat["worker"], chat["room"], _png(), "photo", "p.png")
    record = MessageFile.objects.get(message_id=up.message_id).file
    assert can_read_file(chat["worker2"], record)
    assert can_read_file(chat["mgr"], record)  # transparent supervisor
    assert not can_read_file(chat["worker_b"], record)


def test_retention_removes_media_keeps_text(chat, login_as):
    up = uploads.start(
        chat["worker"],
        chat["room"],
        "photo",
        len(_png()),
        "p.png",
        str(uuid.uuid4()),
        caption="بلبرینگ فرسوده",
    )
    up = uploads.put_chunk(chat["worker"], up.pk, 0, _png())
    mf = MessageFile.objects.get(message_id=up.message_id)
    mf.file.expires_at = timezone.now() - timedelta(days=1)
    mf.file.save()
    assert expire_media() == 1
    mf.refresh_from_db()
    assert mf.expired_at is not None and mf.message.body == "بلبرینگ فرسوده"
    page = login_as(chat["worker2"]).get(f"/chat/{chat['room']}/").content.decode()
    assert "این رسانه طبق زمان نگهداری حذف شد." in page and "بلبرینگ فرسوده" in page


def test_storage_cap(chat):
    set_setting("media.storage_cap_gb", 1, actor=None)
    uploads.start(chat["worker"], chat["room"], "photo", 1000, "a.png", str(uuid.uuid4()))
    from unittest import mock

    with (
        mock.patch.object(uploads, "storage_used", return_value=1024**3),
        pytest.raises(services.ChatError, match="پر است"),
    ):
        uploads.start(chat["worker"], chat["room"], "photo", 1000, "b.png", str(uuid.uuid4()))


def test_upload_http_flow(chat, login_as):
    client = login_as(chat["worker"])
    data = _png()
    cu = str(uuid.uuid4())
    started = client.post(
        f"/chat/{chat['room']}/upload/",
        {"kind": "photo", "size": len(data), "name": "p.png", "client_uuid": cu},
    )
    assert started.json()["received"] == 0
    done = client.post(f"/chat/upload/{cu}/?offset=0", data, content_type="application/octet-stream")
    assert done.json()["message"]
    assert client.get(f"/chat/upload/{cu}/").json()["received"] == len(data)
    outsider = login_as(chat["worker_b"]).post(
        f"/chat/{chat['room']}/upload/", {"kind": "photo", "size": 10, "client_uuid": str(uuid.uuid4())}
    )
    assert outsider.status_code == 400


def test_ffmpeg_helper_present_in_path_or_skipped():
    assert media.ffmpeg_available() == bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
