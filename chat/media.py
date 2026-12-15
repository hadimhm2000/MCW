"""Chat media (map 9.3): server-side validation and re-encoding before a file is stored.

Every photo is re-drawn from pixels (no EXIF/GPS) by core.files. Video and voice are re-encoded with
ffmpeg so that only clean, playable streams are kept (metadata removed, length cut at the limit).
A file that ffprobe cannot read is refused as corrupted. Without ffmpeg (a bare Windows dev box) the
upload is still type/size checked, but not re-encoded; `ffmpeg_available()` reports it to the admin.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from core.config import get_setting
from core.files import FileRejectedError, check_upload, probe_duration
from core.models import FileKind

CORRUPTED = "فایل خراب است یا قابل پخش نیست."
TIMEOUT_SECONDS = 120


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def limits() -> dict[str, dict[str, int]]:
    value = get_setting("media.limits")
    return value if isinstance(value, dict) else {}


def _fa(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _duration(seconds: int) -> str:
    return f"{_fa(seconds // 60)} دقیقه" if seconds >= 60 and seconds % 60 == 0 else f"{_fa(seconds)} ثانیه"


def limits_note() -> str:
    """The note under the composer, built from the settings in the design's exact wording."""
    lim = limits()
    video = lim.get("video", {}).get("max_seconds", 30)
    voice = lim.get("voice", {}).get("max_seconds", 180)
    photo = lim.get("photo", {}).get("max_mb", 10)
    doc = lim.get("doc", {}).get("max_mb", 10)
    return (
        f"ویدیو تا {_duration(int(video))} · ویس تا {_duration(int(voice))} · "
        f"عکس تا {_fa(int(photo))} مگابایت · فایل تا {_fa(int(doc))} مگابایت"
    )


def _ffmpeg(args: list[str], data: bytes, suffix: str) -> bytes:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return data
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in", Path(tmp) / f"out{suffix}"
        src.write_bytes(data)
        result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(src), *args, str(dst)],
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
            raise FileRejectedError(CORRUPTED)
        return dst.read_bytes()


def prepare(data: bytes, kind: str) -> bytes:
    """Validate (type, size, length) and return the bytes to store. Raises FileRejectedError."""
    checked = check_upload(data, kind)  # magic bytes, size; images re-drawn here
    if kind not in (FileKind.VIDEO, FileKind.VOICE) or not ffmpeg_available():
        return checked.data
    if probe_duration(checked.data) is None:
        raise FileRejectedError(CORRUPTED)
    max_seconds = str(int(limits().get(kind, {}).get("max_seconds", 30 if kind == FileKind.VIDEO else 180)))
    if kind == FileKind.VIDEO:
        return _ffmpeg(
            [
                "-t", max_seconds, "-map_metadata", "-1", "-map", "0:v:0", "-map", "0:a:0?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                "-vf", "scale='min(1280,iw)':-2", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
            ],
            checked.data,
            ".mp4",
        )  # fmt: skip
    # AAC in .m4a plays on every phone (iPhone Safari cannot play Ogg/Opus or WebM voice notes)
    return _ffmpeg(
        [
            "-t", max_seconds, "-map_metadata", "-1", "-vn", "-ac", "1",
            "-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart",
        ],
        checked.data,
        ".m4a",
    )  # fmt: skip
