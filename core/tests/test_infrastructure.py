"""Tests that prove the skeleton is wired correctly."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.db import connection

from core.tasks import ping

BASE_DIR = Path(settings.BASE_DIR)


@pytest.mark.django_db
def test_database_is_postgresql() -> None:
    assert connection.vendor == "postgresql"
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version_num")
        (version,) = cursor.fetchone()
    assert int(version) >= 140000


def test_all_apps_installed() -> None:
    for app in ("core", "org", "identity", "work", "shift", "chat", "forms", "letters", "reports"):
        assert app in settings.INSTALLED_APPS


@pytest.mark.django_db
def test_celery_task_runs_eagerly_in_tests() -> None:
    assert ping.delay().get(timeout=5) == "pong"


def _storage_backend(file_storage: str) -> str:
    """Import base settings in a clean interpreter with the given FILE_STORAGE."""
    env = {
        **os.environ,
        "FILE_STORAGE": file_storage,
        "ENV_FILE": str(BASE_DIR / "does-not-exist.env"),
        "DJANGO_SECRET_KEY": "x",
        "DATABASE_URL": "postgres://u:p@localhost:5432/db",
        "MINIO_ENDPOINT_URL": "http://minio:9000",
        "MINIO_ACCESS_KEY": "a",
        "MINIO_SECRET_KEY": "b",
    }
    code = "from karghahyar.settings import base; print(base.STORAGES['default']['BACKEND'])"
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], cwd=BASE_DIR, env=env, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def test_file_storage_switch_local() -> None:
    assert _storage_backend("local") == "django.core.files.storage.FileSystemStorage"


def test_file_storage_switch_minio() -> None:
    assert _storage_backend("minio") == "storages.backends.s3.S3Storage"


def test_sqlite_is_refused() -> None:
    env = {
        **os.environ,
        "ENV_FILE": str(BASE_DIR / "does-not-exist.env"),
        "DJANGO_SECRET_KEY": "x",
        "DATABASE_URL": "sqlite:///db.sqlite3",
        "FILE_STORAGE": "local",
    }
    result = subprocess.run(
        [sys.executable, "-c", "import karghahyar.settings.base"],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "PostgreSQL" in result.stderr
