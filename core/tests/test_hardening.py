"""Step 3.12: audit chain job, encrypted backups + restore test, health watch, headers, rate limit, RLS audit."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.core.management import call_command

from core import backup, tasks
from core.activity import ChainReport
from core.config import set_setting
from core.models import ActivityEvent, Notification
from core.rls_audit import audit

pytestmark = pytest.mark.django_db


@pytest.fixture
def backups(tmp_path: Path, settings: Any) -> Path:
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.FILE_STORAGE = "local"
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "logo.png").write_bytes(b"\x89PNG fake")
    return Path(settings.BACKUP_DIR)


def test_encryption_round_trip_and_wrong_key(tmp_path: Path, settings: Any) -> None:
    src = tmp_path / "plain.bin"
    src.write_bytes(b"x" * (backup.CHUNK + 10))  # two chunks
    enc, out = tmp_path / "a.kbak", tmp_path / "back.bin"
    backup.encrypt_file(src, enc)
    assert b"xxxx" not in enc.read_bytes()[:200]
    backup.decrypt_file(enc, out)
    assert out.read_bytes() == src.read_bytes()
    settings.BACKUP_ENCRYPTION_KEY = Fernet.generate_key().decode()  # another key
    with pytest.raises(backup.BackupError, match="wrong key"):
        backup.decrypt_file(enc, out)


def test_backup_keeps_n_copies_and_restore_test_really_restores(backups: Path, admin_person: Any) -> None:
    set_setting("backup.keep_copies", 3, actor=None)
    backups.mkdir(parents=True, exist_ok=True)
    for name in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (backups / f"karghahyar_{name}.kbak").write_bytes(b"old")
    path = backup.run_backup()
    assert path.exists() and [p.name for p in backup.backups()][-1] == path.name
    assert len(backup.backups()) == 3  # the oldest one was pruned
    folder = backups / "x"
    folder.mkdir()
    dump = backup.extract(path, folder)
    assert dump.exists() and (folder / "media" / "logo.png").read_bytes() == b"\x89PNG fake"
    report = backup.restore_test(path)
    assert report.ok, report.error
    assert report.checks["django_migrations"][1] > 0
    assert tasks.restore_test() is True
    assert ActivityEvent.objects.filter(action="backup.restore_tested").exists()


def test_failed_backup_alerts_the_admin(backups: Path, admin_person: Any) -> None:
    with mock.patch("core.backup.run_backup", side_effect=backup.BackupError("pg_dump failed")):
        assert tasks.nightly_backup() == ""
    note = Notification.objects.get(person=admin_person, kind="system.backup_failed")
    assert "pg_dump" not in note.title


def test_audit_chain_job(admin_person: Any) -> None:
    assert tasks.verify_audit_chain() is True
    assert ActivityEvent.objects.filter(action="audit.chain_verified").exists()
    with mock.patch("core.activity.verify_chain", return_value=ChainReport(False, 10, 11, "hash mismatch")):
        assert tasks.verify_audit_chain() is False
    assert Notification.objects.filter(person=admin_person, kind="system.audit_broken").exists()
    assert ActivityEvent.objects.filter(action="audit.chain_broken").exists()


def test_health_watch_alerts_once(backups: Path, admin_person: Any) -> None:
    cache.clear()
    assert "backup:missing" in tasks.watch_health()
    tasks.watch_health()
    assert Notification.objects.filter(person=admin_person, kind="system.health").count() == 1


def test_security_headers(client: Any) -> None:
    response = client.get("/offline/")
    assert response.status_code == 200
    csp = response["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "geolocation=()" in response["Permissions-Policy"]
    assert response["X-Frame-Options"] == "DENY" and response["X-Content-Type-Options"] == "nosniff"


def test_write_rate_limit(client: Any, settings: Any) -> None:
    settings.WRITE_RATE_LIMIT_ENABLED = True
    cache.clear()
    set_setting("security.write_rate_per_minute", 10, actor=None)
    codes = [client.post("/login/", {}).status_code for _ in range(12)]
    assert 429 in codes and codes[0] != 429
    assert client.get("/offline/").status_code == 200  # reading is never limited


def test_rls_audit_has_no_unreviewed_table() -> None:
    result = audit()
    assert result.failing == []
    assert {"persons", "requests", "letters", "submissions", "record_views", "report_schedules"} <= set(
        result.protected
    )
    call_command("rls_audit")
