"""Base settings shared by every environment.

All values that differ between machines come from environment variables
(or a `.env` file in the project root). Business settings (limits, times,
factory data) do NOT belong here: they live in the database `settings` table.
"""

from pathlib import Path
from typing import Any

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
# ENV_FILE lets Windows users point to another file, e.g. `.env.windows`.
_env_file = Path(env.str("ENV_FILE", default=str(BASE_DIR / ".env")))
if _env_file.is_file():
    # utf-8-sig: Notepad/PowerShell may save .env with a BOM, which would hide the first key
    environ.Env.read_env(str(_env_file), encoding="utf-8-sig")

SECRET_KEY = env.str("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS: list[str] = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

DJANGO_APPS = [
    "daphne",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "channels",
    "storages",
]
LOCAL_APPS = [
    "core",
    "org",
    "identity",
    "work",
    "shift",
    "chat",
    "forms",
    "letters",
    "reports",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.security_middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "core.middleware.RlsTransactionMiddleware",
    "identity.middleware.PersonSessionMiddleware",
    "core.security_middleware.WriteRateLimitMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "karghahyar.urls"
WSGI_APPLICATION = "karghahyar.wsgi.application"
ASGI_APPLICATION = "karghahyar.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.karghahyar",
            ],
        },
    },
]

# PostgreSQL only (never SQLite): Row-Level Security needs it.
# DATABASE_URL       = runtime connection of web/worker/beat, as the app role (NOT the table owner)
# DATABASE_OWNER_URL = owner of the tables; used only by `migrate` and by the test runner.
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = False
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
if DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
    raise environ.ImproperlyConfigured("DATABASE_URL must point to PostgreSQL (RLS needs it).")
DATABASE_OWNER: dict[str, Any] = (
    env.db("DATABASE_OWNER_URL") if env.str("DATABASE_OWNER_URL", default="") else dict(DATABASES["default"])
)
# Name and password of the non-owner role the app uses; created by migration core 0003.
DB_APP_ROLE = env.str("DB_APP_ROLE", default="karghahyar_app")
DB_APP_PASSWORD = env.str("DB_APP_PASSWORD", default="")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS: list[dict[str, Any]] = []
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LANGUAGE_CODE = "fa"
TIME_ZONE = env.str("TIME_ZONE", default="Asia/Tehran")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env.str("MEDIA_ROOT", default="media"))
if not MEDIA_ROOT.is_absolute():
    MEDIA_ROOT = BASE_DIR / MEDIA_ROOT

# --- File storage -----------------------------------------------------------
# Unfinished chat uploads (chunks) wait here until the last chunk arrives.
CHAT_UPLOAD_DIR = Path(env.str("CHAT_UPLOAD_DIR", default=str(MEDIA_ROOT / "chat_uploads")))

# FILE_STORAGE=minio (production, Docker) or local (Windows dev without Docker).
FILE_STORAGE = env.str("FILE_STORAGE", default="minio")
if FILE_STORAGE == "local":
    _default_storage: dict[str, Any] = {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(MEDIA_ROOT)},
    }
elif FILE_STORAGE == "minio":
    _default_storage = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": env.str("MINIO_ENDPOINT_URL"),
            "access_key": env.str("MINIO_ACCESS_KEY"),
            "secret_key": env.str("MINIO_SECRET_KEY"),
            "bucket_name": env.str("MINIO_BUCKET", default="karghahyar"),
            "region_name": env.str("MINIO_REGION", default="us-east-1"),
            "default_acl": "private",
            "querystring_auth": True,
            "querystring_expire": env.int("MINIO_URL_EXPIRE_SECONDS", default=300),
            "file_overwrite": False,
            "addressing_style": "path",
            "signature_version": "s3v4",
        },
    }
else:
    raise environ.ImproperlyConfigured("FILE_STORAGE must be 'local' or 'minio'.")

STORAGES = {
    "default": _default_storage,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Dev-only pages such as /dev/styleguide/ (on by default only with DEBUG).
STYLEGUIDE_ENABLED = env.bool("STYLEGUIDE_ENABLED", default=DEBUG)
FILE_SCANNER = env.str("FILE_SCANNER", default="")
FIELD_ENCRYPTION_KEY = env.str("FIELD_ENCRYPTION_KEY", default="")
STARTER_PACKS_DIR = BASE_DIR / "starter_packs"

# --- Redis, Channels, Celery -------------------------------------------------
REDIS_URL = env.str("REDIS_URL", default="redis://localhost:6379/0")

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    },
}

CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = env.str("CELERY_RESULT_BACKEND", default=REDIS_URL)
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)

# --- REST framework: default deny ------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["core.permissions.HasPermission"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

# --- Security defaults (tightened further in prod) --------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
# Extra origins allowed for images/media/fetch, e.g. the MinIO address used in signed URLs.
CSP_EXTRA_SOURCES = env.list("CSP_EXTRA_SOURCES", default=[])
# Trust X-Forwarded-For only behind your own reverse proxy (IIS/nginx); used for rate limits.
USE_X_FORWARDED_FOR = env.bool("USE_X_FORWARDED_FOR", default=False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", default="INFO")},
}

# Periodic jobs (celery beat). Times that matter to the business come from the settings table.
from celery.schedules import crontab  # noqa: E402

CELERY_BEAT_SCHEDULE = {
    "purge-expired-files": {"task": "core.tasks.purge_expired_files", "schedule": crontab(minute=30, hour=3)},
    "hr-sync": {"task": "identity.tasks.sync_hr_sources", "schedule": crontab(minute=5)},
    "escalations": {"task": "shift.tasks.run_escalations", "schedule": crontab()},  # every minute
    "chat-media-retention": {"task": "chat.tasks.expire_media", "schedule": crontab(minute=45, hour=3)},
    "announcement-reminders": {"task": "chat.tasks.announcement_reminders", "schedule": crontab(minute=20)},
    "chat-observers": {"task": "chat.tasks.refresh_observers", "schedule": crontab(minute=15)},
    "scheduled-reports": {
        "task": "reports.tasks.send_scheduled_reports",
        "schedule": crontab(minute=10, hour=6),
    },
    # Operations (step 3.12): /health reads the heartbeat; the off-server copy runs at 03:00.
    "worker-heartbeat": {"task": "core.tasks.heartbeat", "schedule": crontab(minute="*/5")},
    "watch-health": {"task": "core.tasks.watch_health", "schedule": crontab(minute="*/15")},
    "nightly-backup": {"task": "core.tasks.nightly_backup", "schedule": crontab(minute=0, hour=2)},
    "verify-audit-chain": {"task": "core.tasks.verify_audit_chain", "schedule": crontab(minute=30, hour=2)},
    "weekly-restore-test": {
        "task": "core.tasks.restore_test",
        "schedule": crontab(minute=0, hour=4, day_of_week="friday"),
    },
}

# Encrypted backups (core/backup.py). Keep a copy of the key OFF this server.
BACKUP_DIR = Path(env.str("BACKUP_DIR", default=str(BASE_DIR / "backups")))
BACKUP_ENCRYPTION_KEY = env.str("BACKUP_ENCRYPTION_KEY", default="")
# Folder with pg_dump/pg_restore/psql when they are not on PATH (e.g. C:\Program Files\PostgreSQL\16\bin).
PG_BIN_DIR = env.str("PG_BIN_DIR", default="")

# E-mail (only scheduled reports use it). Leave EMAIL_HOST empty to keep reports in-app only.
EMAIL_HOST = env.str("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env.str("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env.str("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="karghahyar@localhost")
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.dummy.EmailBackend"
)

# Cache (login rate limiting). Redis in every environment that runs several processes.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": env.str("CACHE_URL", default=REDIS_URL),
    }
}

# Public address used in SMS links ("it wasn't me"); falls back to the request host.
SITE_URL = env.str("SITE_URL", default="")
# Chromium for official PDFs (Playwright). Empty = the browser installed by `playwright install chromium`.
PLAYWRIGHT_CHROMIUM = env.str("PLAYWRIGHT_CHROMIUM", default="")
# SMS gateway: dotted path of an identity.sms.SmsProvider implementation.
SMS_PROVIDER = env.str("SMS_PROVIDER", default="identity.sms.MockSmsProvider")

# Web Push (VAPID). Generate keys once (e.g. `vapid --gen`) and keep the private key secret.
PUSH_PROVIDER = env.str("PUSH_PROVIDER", default="core.delivery.WebPushProvider")
VAPID_PUBLIC_KEY = env.str("VAPID_PUBLIC_KEY", default="")
# Optional proxy for Web Push requests only (Google/Apple push services may refuse a server in Iran).
PUSH_PROXY = env.str("PUSH_PROXY", default="")
VAPID_PRIVATE_KEY = env.str("VAPID_PRIVATE_KEY", default="")
VAPID_SUBJECT = env.str("VAPID_SUBJECT", default="mailto:admin@localhost")
