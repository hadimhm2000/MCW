# Karghahyar (کارگاه‌یار)

An internal web app (installable PWA) for communication and paperwork between roles in a factory:
role tree, requests and approvals, tasks, shift handover, messenger, forms, signatures, letters,
activity log and reports. It is **not** an ERP. Rules for contributors and coding agents: [AGENTS.md](AGENTS.md).
The Persian specs in [`docs/`](docs/) are the source of truth.

## Stack

Python 3.12, Django 5 + DRF, PostgreSQL 16 (Row-Level Security), Django Channels (ASGI, Daphne) + Redis,
Celery + Celery beat, MinIO (S3) for files, Django templates + HTMX + Alpine.js for the UI.

## Layout

```
karghahyar/        project package: settings (base/dev/prod/test), urls, asgi, celery
core/ org/ identity/                      apps filled in phase 1
work/ shift/ chat/ forms/ letters/ reports/  apps for later phases (empty for now)
docs/              Persian specs, UI references, windows_no_docker.md
docs_fa/           Persian documents written during development
phases/            phase prompts
starter_packs/     optional sample data (empty, tile_factory)
docker/minio/      MinIO image built from source
requirements/      base.txt (runtime), dev.txt (tests, lint, types)
```

## Option A: Docker (Linux server or any machine with Docker)

```bash
cp .env.example .env        # then change every secret in .env
docker compose up --build   # or: make up
```

Services: `web` (Daphne on port 8000), `worker` (Celery), `beat` (Celery beat), `postgres`, `redis`, `minio`.
The web container applies migrations and creates the private MinIO bucket on start.
Check: `curl http://localhost:8000/health` returns `{"status": "ok", "database": "up"}`.

The first build compiles MinIO from its source code (MinIO no longer publishes community
images on Docker Hub), which takes a few minutes.

| Command | What it does |
| --- | --- |
| `make up` / `make down` | start / stop everything |
| `make migrate` | apply migrations |
| `make test` | run `pytest` against the PostgreSQL service |
| `make lint` | `ruff check`, `ruff format --check`, `mypy` |
| `make shell` | Django shell |

For production set `DJANGO_SETTINGS_MODULE=karghahyar.settings.prod`, `INSTALL_DEV=false`,
`DJANGO_DEBUG=false` and real `DJANGO_ALLOWED_HOSTS` in `.env`, and put an HTTPS reverse proxy in front of `web`.
PostgreSQL, Redis and MinIO are not published to the host.

## Option B: Windows without Docker

See **[docs/windows_no_docker.md](docs/windows_no_docker.md)**. Short version, after installing
Python 3.12, PostgreSQL 16 and Memurai yourself:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\make.ps1 setup      # .venv + packages + .env from .env.windows.example
# edit .env (secret key, database password)
.\make.ps1 migrate
.\make.ps1 up         # web + worker + beat in three windows
.\make.ps1 test
```

Files are stored on the local disk (`FILE_STORAGE=local`). The database is always PostgreSQL.

## Option C: Linux/macOS without Docker

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements/dev.txt
cp .env.windows.example .env   # same values work: local PostgreSQL, local Redis, FILE_STORAGE=local
python manage.py migrate
daphne karghahyar.asgi:application            # web
celery -A karghahyar worker -l info           # worker
celery -A karghahyar beat -l info             # beat
pytest && ruff check . && mypy .
```

## Configuration

All machine-specific values come from environment variables (or `.env`; set `ENV_FILE` to use another file).
See `.env.example` and `.env.windows.example`. Business settings (limits, times, factory data) are **not**
environment variables: they live in the database `settings` table (from step 1.2 on).

| Variable | Meaning |
| --- | --- |
| `DJANGO_SETTINGS_MODULE` | `karghahyar.settings.dev`, `.prod` or `.test` |
| `DJANGO_SECRET_KEY` | required |
| `DATABASE_URL` | runtime PostgreSQL URL, as the app role that does not own the tables (SQLite is refused) |
| `DATABASE_OWNER_URL` | owner of the tables; used by `migrate` and by `pytest` |
| `DB_APP_ROLE`, `DB_APP_PASSWORD` | the app role that `migrate` creates (RLS applies to it) |
| `FIELD_ENCRYPTION_KEY` | Fernet key for encrypted fields (national ID, TOTP secrets) |
| `REDIS_URL` | Redis for Channels and Celery |
| `FILE_STORAGE` | `minio` (default) or `local` |
| `MINIO_*` | MinIO endpoint, keys, bucket (only for `FILE_STORAGE=minio`) |

## Tests and code quality

`pytest` always runs against a real PostgreSQL server as the owner in `DATABASE_OWNER_URL` (it needs `CREATEDB`
and `CREATEROLE`). The RLS tests switch to the app role with `SET LOCAL ROLE` to prove that policies hold.
`ruff` and `mypy --strict` (with django-stubs) must be clean. Install the git hooks with `pre-commit install`.

## First run

Open the app in a browser. While no admin exists, `/` and `/login/` redirect to the
setup wizard at `/setup/` (factory name and logo, starter pack, first admin with PIN and
authenticator app, CEO post). It runs only once.

Starter packs can also be previewed or loaded from the command line:

```
python manage.py load_starter_pack --list
python manage.py load_starter_pack tile_factory          # preview only
python manage.py load_starter_pack tile_factory --apply  # create what is missing (idempotent)
```

Admin screens (permission `settings.manage`): `/admin/settings/` (factory settings and logo),
`/admin/holidays/` (holidays, CSV import), `/admin/config/` (export/import JSON or Excel).
