# Running Karghahyar on Windows without Docker

This guide is for a development computer that cannot run Docker Desktop.
Everything runs natively: PostgreSQL, a Redis-compatible server, Django (Daphne), Celery and Celery beat.
Uploaded files go to a folder on the local disk (`FILE_STORAGE=local`), so MinIO is not needed.

Production is unchanged: it still uses `docker compose` with PostgreSQL, Redis and MinIO.

> **SQLite is not supported.** Row-Level Security (step 1.4) only exists in PostgreSQL. The settings refuse any other database.

## What you install (once)

You install these yourself; the scripts in this repository never install system software.

| Program | Version | Where to get it |
| --- | --- | --- |
| Python | 3.12 or newer, 64-bit | https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH" and keep the `py` launcher) |
| PostgreSQL | 16 (14+ works) | https://www.postgresql.org/download/windows/ (EDB installer) |
| Memurai (Redis for Windows) | Developer edition | https://www.memurai.com/get-memurai |
| Git | any | https://git-scm.com/download/win |

Alternative to Memurai: Redis inside WSL2 (`sudo apt install redis-server`), reachable on `localhost:6379`.

## 1. PostgreSQL

1. Run the EDB installer. Keep the default port **5432**, set a password for the `postgres` superuser, and let it install the Windows service.
   You can skip Stack Builder.
2. Open **SQL Shell (psql)** from the Start menu (press Enter for the defaults, then type the `postgres` password) and run:

   ```sql
   CREATE ROLE karghahyar LOGIN PASSWORD 'change-me' CREATEDB CREATEROLE;
   CREATE DATABASE karghahyar OWNER karghahyar;
   ```

   `karghahyar` owns the tables. `CREATEDB` is needed because `pytest` creates and drops a separate
   `test_karghahyar` database; `CREATEROLE` lets the first `migrate` create the app role `karghahyar_app`.
   The app itself connects as `karghahyar_app`, which does not own the tables, so Row-Level Security
   cannot be bypassed.
3. Check that the service runs: `Get-Service postgresql*` in PowerShell shows `Running`.

## 2. Memurai (Redis)

1. Run the Memurai installer with the defaults. It installs a Windows service on port **6379**.
2. Check it: `memurai-cli ping` answers `PONG`.

## 3. Get the code and the Python packages

Open PowerShell in the project folder:

```powershell
# Allow the helper script for this window only
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

.\make.ps1 setup
```

`setup` creates a virtual environment in `.venv`, installs the packages from `requirements\dev.txt`
(only inside `.venv`), and copies `.env.windows.example` to `.env` if there is no `.env` yet.

## 4. Edit `.env`

Open `.env` in a text editor and change at least:

- `DJANGO_SECRET_KEY`: any long random string. To make one:
  `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"`
- `DATABASE_OWNER_URL`: the password you gave the `karghahyar` role,
  e.g. `postgres://karghahyar:YOUR_PASSWORD@localhost:5432/karghahyar`
- `DB_APP_PASSWORD` and the same password inside `DATABASE_URL`
  (`postgres://karghahyar_app:APP_PASSWORD@localhost:5432/karghahyar`). `migrate` creates this role.
- `FIELD_ENCRYPTION_KEY`: run the command shown in the file and paste the result.

Keep `FILE_STORAGE=local`. Uploaded files are stored in the `media\` folder of the project.

To keep several env files, set `ENV_FILE` before running a command, e.g. `$env:ENV_FILE = "C:\path\to\my.env"`.

## 5. Create the tables and start everything

```powershell
.\make.ps1 migrate
.\make.ps1 up
```

`up` runs the migrations and opens three PowerShell windows: **web** (Daphne on http://localhost:8000),
**worker** (Celery) and **beat** (Celery beat). Close the windows to stop them.

Check that it works: open http://localhost:8000/health. You should see `{"status": "ok", "database": "up"}`.

To run one service in the current window instead: `.\make.ps1 web`, `.\make.ps1 worker` or `.\make.ps1 beat`.

Celery's default worker pool does not work on Windows, so the script starts the worker with `--pool=solo`.
That is fine for development.

## 6. Tests, lint, shell

| Makefile (Docker) | Windows | What it does |
| --- | --- | --- |
| `make up` | `.\make.ps1 up` | start web, worker and beat |
| `make migrate` | `.\make.ps1 migrate` | apply migrations |
| `make test` | `.\make.ps1 test` | `pytest` against your local PostgreSQL |
| `make lint` | `.\make.ps1 lint` | `ruff` and `mypy` |
| `make shell` | `.\make.ps1 shell` | Django shell |

## Troubleshooting

- **`password authentication failed`**: the password in `DATABASE_URL` does not match the `karghahyar` role.
- **`permission denied to create database`** when running tests: run `ALTER ROLE karghahyar CREATEDB;` in psql as `postgres`.
- **`Error 10061 connecting to localhost:6379`**: Memurai is not running. Start it with `Start-Service Memurai`.
- **`DATABASE_URL must point to PostgreSQL`**: you used a `sqlite://` URL. Use PostgreSQL.
- **The script is blocked**: run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in the same window.
- **`py` is not found**: reinstall Python with the "py launcher" option, or edit `make.ps1` to call `python` instead.
