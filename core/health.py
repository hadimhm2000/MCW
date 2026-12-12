"""Simple server health checks (step 3.12): database, cache/Redis, background worker, backups, disk.

Results are only «ok» or a short problem code: no data and no hostnames are exposed.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

from django.conf import settings
from django.core.cache import cache
from django.db import connection

from core.config import get_int

HEARTBEAT_KEY = "kh:worker-heartbeat"
HEARTBEAT_MAX_AGE = 20 * 60  # seconds: beat sends one every 5 minutes
MIN_FREE_DISK_GB = 2.0


def beat() -> None:
    cache.set(HEARTBEAT_KEY, datetime.now(UTC).timestamp(), timeout=24 * 3600)


def check_database() -> str:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception:
        return "down"
    return "ok"


def check_cache() -> str:
    try:
        cache.set("kh:health-probe", 1, timeout=30)
        return "ok" if cache.get("kh:health-probe") == 1 else "down"
    except Exception:
        return "down"


def check_worker(now: float | None = None) -> str:
    try:
        last = cache.get(HEARTBEAT_KEY)
    except Exception:
        return "unknown"
    if last is None:
        return "no_heartbeat"
    now = now or datetime.now(UTC).timestamp()
    return "ok" if now - float(last) < HEARTBEAT_MAX_AGE else "stale"


def check_backup() -> str:
    from core.backup import last_backup_age_hours

    try:
        age = last_backup_age_hours()
    except Exception:
        return "unknown"
    if age is None:
        return "missing"
    return "ok" if age <= get_int("backup.max_age_hours") else "old"


def check_disk() -> str:
    try:
        free = shutil.disk_usage(settings.BASE_DIR).free / 1024**3
    except OSError:
        return "unknown"
    return "ok" if free >= MIN_FREE_DISK_GB else "low"


def report() -> dict[str, str]:
    out = {"database": check_database(), "cache": check_cache()}
    if out["database"] == "ok":
        out["worker"] = check_worker()
        out["backup"] = check_backup()
    out["disk"] = check_disk()
    return out


def problems(result: dict[str, str]) -> list[str]:
    return [f"{k}:{v}" for k, v in result.items() if v != "ok"]
