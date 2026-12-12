"""Encrypted nightly backup and a real restore test (section 18: «پشتیبان رمزنگاری‌شده با کلید جدا از سرور
و آزمون بازیابی»).

A backup is one file `karghahyar_<UTC time>.kbak`: a tar archive (database dump made by `pg_dump -Fc`
and, with local file storage, the media folder) encrypted in chunks with BACKUP_ENCRYPTION_KEY.
That key is not the field-encryption key; keep a copy of it away from the server, or the backups
cannot be read.

File format: b"KHBK1\\n" then repeated [4-byte big-endian length][Fernet token] chunks.
"""

from __future__ import annotations

import logging
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.config import get_int

logger = logging.getLogger(__name__)

MAGIC = b"KHBK1\n"
CHUNK = 8 * 1024 * 1024
SUFFIX = ".kbak"


class BackupError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = getattr(settings, "BACKUP_ENCRYPTION_KEY", "")
    if not key:
        raise ImproperlyConfigured("BACKUP_ENCRYPTION_KEY is not set.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError):
        raise ImproperlyConfigured("BACKUP_ENCRYPTION_KEY is not a valid Fernet key.") from None


def backup_dir() -> Path:
    path = Path(settings.BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def encrypt_file(src: Path, dst: Path) -> None:
    f = _fernet()
    with src.open("rb") as inp, dst.open("wb") as out:
        out.write(MAGIC)
        while chunk := inp.read(CHUNK):
            token = f.encrypt(chunk)
            out.write(struct.pack(">I", len(token)))
            out.write(token)


def _chunks(src: Path) -> Iterator[bytes]:
    f = _fernet()
    with src.open("rb") as inp:
        if inp.read(len(MAGIC)) != MAGIC:
            raise BackupError("not a Karghahyar backup file")
        while header := inp.read(4):
            if len(header) != 4:
                raise BackupError("backup file is truncated")
            (size,) = struct.unpack(">I", header)
            token = inp.read(size)
            if len(token) != size:
                raise BackupError("backup file is truncated")
            try:
                yield f.decrypt(token)
            except InvalidToken:
                raise BackupError("wrong key or damaged backup") from None


def decrypt_file(src: Path, dst: Path) -> None:
    with dst.open("wb") as out:
        for chunk in _chunks(src):
            out.write(chunk)


def _pg_env(db: dict[str, Any]) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "LANG")}
    env["PGPASSWORD"] = str(db.get("PASSWORD") or "")
    return env


def _pg_args(db: dict[str, Any]) -> list[str]:
    args = []
    if db.get("HOST"):
        args += ["-h", str(db["HOST"])]
    if db.get("PORT"):
        args += ["-p", str(db["PORT"])]
    if db.get("USER"):
        args += ["-U", str(db["USER"])]
    return args


def _tool(name: str) -> str:
    folder = getattr(settings, "PG_BIN_DIR", "")
    if folder:
        candidate = Path(folder) / (name + (".exe" if os.name == "nt" else ""))
        return str(candidate)
    found = shutil.which(name)
    if not found:
        raise BackupError(f"{name} was not found; set PG_BIN_DIR to the PostgreSQL bin folder")
    return found


def _run(cmd: list[str], db: dict[str, Any]) -> None:
    result = subprocess.run(cmd, env=_pg_env(db), capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        # pg tools print object names, never row data; keep the first error line (or the last line)
        lines = (result.stderr or "").strip().splitlines()
        errors = [line for line in lines if "error" in line.lower() and "errors ignored" not in line]
        detail = (errors or lines[-1:] or [""])[0]
        raise BackupError(f"{Path(cmd[0]).name} failed: {detail[:300]}")


def owner_db() -> dict[str, Any]:
    """Owner credentials for the database the app is connected to right now."""
    from django.db import connection

    return {**settings.DATABASE_OWNER, "NAME": connection.settings_dict["NAME"]}


def run_backup(now: datetime | None = None) -> Path:
    """Dump the database (+ local media), encrypt, keep the newest N copies. Returns the new file."""
    _fernet()  # fail early without a key
    now = now or datetime.now(UTC)
    db = owner_db()
    target = backup_dir() / f"karghahyar_{now:%Y%m%d-%H%M%S}{SUFFIX}"
    with tempfile.TemporaryDirectory(prefix="khbk_") as tmp:
        dump = Path(tmp) / "db.dump"
        _run([_tool("pg_dump"), *_pg_args(db), "-Fc", "-f", str(dump), str(db["NAME"])], db)
        bundle = Path(tmp) / "bundle.tar"
        with tarfile.open(bundle, "w") as tar:
            tar.add(dump, arcname="db.dump")
            media = Path(settings.MEDIA_ROOT)
            if settings.FILE_STORAGE == "local" and media.exists():
                tar.add(media, arcname="media")
        partial = target.with_suffix(".part")
        encrypt_file(bundle, partial)
        partial.replace(target)
    prune()
    logger.info("Backup written: %s", target.name)
    return target


def backups() -> list[Path]:
    return sorted(backup_dir().glob(f"karghahyar_*{SUFFIX}"))


def prune() -> list[Path]:
    keep = get_int("backup.keep_copies")
    old = backups()[:-keep] if keep > 0 else []
    for path in old:
        path.unlink(missing_ok=True)  # retention of backup files, not business data
    return old


def latest() -> Path | None:
    files = backups()
    return files[-1] if files else None


def last_backup_age_hours(now: datetime | None = None) -> float | None:
    path = latest()
    if path is None:
        return None
    now = now or datetime.now(UTC)
    return (now.timestamp() - path.stat().st_mtime) / 3600


def extract(path: Path, folder: Path) -> Path:
    """Decrypt a backup into folder; returns the path of db.dump (media/ sits next to it)."""
    bundle = folder / "bundle.tar"
    decrypt_file(path, bundle)
    with tarfile.open(bundle) as tar:
        tar.extractall(folder, filter="data")
    bundle.unlink()
    return folder / "db.dump"


@dataclass
class RestoreReport:
    ok: bool
    backup: str
    checks: dict[str, tuple[int, int]]  # table -> (live rows, restored rows)
    error: str = ""


CHECK_TABLES = ("django_migrations", "persons", "positions", "activity_events")


def _counts(db: dict[str, Any], name: str) -> dict[str, int]:
    import psycopg

    out = {}
    from psycopg.conninfo import make_conninfo

    parts = {
        "dbname": name,
        "user": db.get("USER"),
        "password": db.get("PASSWORD"),
        "host": db.get("HOST"),
        "port": db.get("PORT"),
    }
    conninfo = make_conninfo(**{k: str(v) for k, v in parts.items() if v})
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        for table in CHECK_TABLES:
            cur.execute(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table names
            row = cur.fetchone()
            out[table] = int(row[0]) if row else 0
    return out


def restore_test(path: Path | None = None) -> RestoreReport:
    """Restore a backup into a scratch database, compare row counts, then drop the scratch database.

    The scratch database is `<name>_restore_check`; it is created and removed by this test only.
    The live database is never touched.
    """
    path = path or latest()
    if path is None:
        return RestoreReport(False, "", {}, "no backup found")
    db = owner_db()
    scratch = f"{db['NAME']}_restore_check"
    admin = [*_pg_args(db), "-d", str(db["NAME"])]
    psql = _tool("psql")
    with tempfile.TemporaryDirectory(prefix="khrs_") as tmp:
        try:
            dump = extract(path, Path(tmp))
            _run([psql, *admin, "-v", "ON_ERROR_STOP=1", "-c", f'DROP DATABASE IF EXISTS "{scratch}"'], db)
            _run([psql, *admin, "-v", "ON_ERROR_STOP=1", "-c", f'CREATE DATABASE "{scratch}"'], db)
            try:
                restore = [_tool("pg_restore"), *_pg_args(db), "--no-owner", "--no-privileges", "-d", scratch]
                _run([*restore, str(dump)], db)
                live, restored = _counts(db, str(db["NAME"])), _counts(db, scratch)
            finally:
                _run([psql, *admin, "-c", f'DROP DATABASE IF EXISTS "{scratch}"'], db)
        except (BackupError, OSError, ImproperlyConfigured) as exc:
            return RestoreReport(False, path.name, {}, str(exc))
    checks = {t: (live[t], restored[t]) for t in CHECK_TABLES}
    # The live database may have grown since the backup; the restored copy must not be empty or larger.
    ok = (
        all(0 < r <= lv or (lv == 0 and r == 0) for lv, r in checks.values())
        and restored["django_migrations"] > 0
    )
    return RestoreReport(ok, path.name, checks)
