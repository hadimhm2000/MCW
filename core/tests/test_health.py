"""Tests for the /health endpoint and the health checks (step 3.12)."""

from datetime import UTC, datetime
from unittest import mock

import pytest
from django.db.utils import OperationalError
from django.test import Client

from core import health


@pytest.mark.django_db
def test_health_ok_shows_only_status_codes(client: Client, tmp_path, settings) -> None:
    settings.BACKUP_DIR = tmp_path
    health.beat()
    (tmp_path / "karghahyar_20260101-000000.kbak").write_bytes(b"x")
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "ok",
        "database": "ok",
        "cache": "ok",
        "worker": "ok",
        "backup": "ok",
        "disk": "ok",
    }
    assert "no-cache" in response["Cache-Control"] or "max-age=0" in response["Cache-Control"]


@pytest.mark.django_db
def test_health_degraded_without_backup_or_worker(client: Client, tmp_path, settings) -> None:
    settings.BACKUP_DIR = tmp_path
    from django.core.cache import cache

    cache.delete(health.HEARTBEAT_KEY)
    body = client.get("/health").json()
    assert body["status"] == "degraded" and body["backup"] == "missing" and body["worker"] == "no_heartbeat"
    assert health.check_worker(now=datetime.now(UTC).timestamp()) == "no_heartbeat"


@pytest.mark.django_db
def test_health_reports_database_down(client: Client) -> None:
    with mock.patch("core.health.connection.cursor", side_effect=OperationalError("down")):
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "down"


@pytest.mark.django_db
def test_health_rejects_post(client: Client) -> None:
    assert client.post("/health").status_code == 405
