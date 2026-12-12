"""Test settings. Tests always run against a real PostgreSQL server."""

from pathlib import Path

from .base import *  # noqa: F403
from .base import DATABASE_OWNER, DATABASES, PLAYWRIGHT_CHROMIUM

# The test runner creates the test database, so it connects as the owner.
# RLS tests switch to the app role with SET LOCAL ROLE.
DATABASES["default"] = {**DATABASE_OWNER, "ATOMIC_REQUESTS": False, "CONN_MAX_AGE": 0}

DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # speed only
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

# Tests never touch MinIO: files go to a throw-away local folder.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(BASE_DIR / ".test_media")},  # noqa: F405
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Fixed test-only key (never use it anywhere else).
FIELD_ENCRYPTION_KEY = "y7mN0sYk3kH2l8b1QXo3yN1dI0nT5uE9mVf8Zr2c4wA="

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
SMS_PROVIDER = "identity.sms.MockSmsProvider"
PUSH_PROVIDER = "core.delivery.MockPushProvider"

# The cloud test box ships Chromium outside Playwright's cache; elsewhere leave it to Playwright.
if not PLAYWRIGHT_CHROMIUM and Path("/opt/pw-browsers/chromium").exists():
    PLAYWRIGHT_CHROMIUM = "/opt/pw-browsers/chromium"

# The write rate limit has its own test (it would trip across the whole suite otherwise).
WRITE_RATE_LIMIT_ENABLED = False
BACKUP_ENCRYPTION_KEY = "MXllZ2hXbU1yX3pLMm9mVDE4c3lQRkx0dm5Vd0ZzeHM="
