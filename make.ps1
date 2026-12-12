<#
.SYNOPSIS
  Windows (no Docker) version of the Makefile.

.DESCRIPTION
  Usage:  .\make.ps1 <target>
  Targets: setup, up, migrate, test, lint, shell, web, worker, beat, help

  Prerequisites (see docs\windows_no_docker.md): Python 3.12+, PostgreSQL 16 running
  as a Windows service, Memurai (or another Redis for Windows) running on port 6379,
  and a `.env` file copied from `.env.windows.example`.

  If PowerShell blocks the script, run once in this window:
    Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("setup", "up", "migrate", "test", "lint", "shell", "web", "worker", "beat", "help")]
    [string]$Target = "help"
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$VenvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

function Assert-Venv {
    if (-not (Test-Path $VenvPython)) {
        throw "Virtual environment not found. Run: .\make.ps1 setup"
    }
}

function Assert-EnvFile {
    if (-not (Test-Path (Join-Path $PSScriptRoot ".env")) -and -not $env:ENV_FILE) {
        throw "No .env file. Copy .env.windows.example to .env and edit it."
    }
}

function Invoke-Py {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$PyArgs)
    & $VenvPython @PyArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

function Start-InNewWindow {
    param([string]$Title, [string]$Command)
    $full = "`$host.UI.RawUI.WindowTitle = '$Title'; Set-Location '$PSScriptRoot'; $Command"
    Start-Process powershell -ArgumentList "-NoExit", "-Command", $full | Out-Null
}

switch ($Target) {
    "setup" {
        # Creates .venv and installs Python packages only (nothing system-wide).
        if (-not (Test-Path $VenvPython)) { py -3.12 -m venv .venv }
        Invoke-Py -m pip install --upgrade pip
        Invoke-Py -m pip install -r requirements\dev.txt
        if (-not (Test-Path ".env")) {
            Copy-Item ".env.windows.example" ".env"
            Write-Host "Created .env from .env.windows.example - edit the passwords in it."
        }
    }
    "up" {
        # Starts web, worker and beat in three separate PowerShell windows.
        Assert-Venv; Assert-EnvFile
        Invoke-Py manage.py migrate --noinput
        Start-InNewWindow "karghahyar web" "& '$VenvPython' -m daphne -b 127.0.0.1 -p 8000 karghahyar.asgi:application"
        # Celery's default prefork pool does not work on Windows: use the solo pool.
        Start-InNewWindow "karghahyar worker" "& '$VenvPython' -m celery -A karghahyar worker --pool=solo --loglevel=info"
        Start-InNewWindow "karghahyar beat" "& '$VenvPython' -m celery -A karghahyar beat --loglevel=info --schedule .\celerybeat-schedule"
        Write-Host "Started. Open http://localhost:8000/health  (close the three windows to stop)."
    }
    "web" { Assert-Venv; Assert-EnvFile; Invoke-Py -m daphne -b 127.0.0.1 -p 8000 karghahyar.asgi:application }
    "worker" { Assert-Venv; Assert-EnvFile; Invoke-Py -m celery -A karghahyar worker --pool=solo --loglevel=info }
    "beat" { Assert-Venv; Assert-EnvFile; Invoke-Py -m celery -A karghahyar beat --loglevel=info --schedule .\celerybeat-schedule }
    "migrate" { Assert-Venv; Assert-EnvFile; Invoke-Py manage.py migrate }
    "test" { Assert-Venv; Assert-EnvFile; Invoke-Py -m pytest }
    "lint" {
        Assert-Venv
        Invoke-Py -m ruff check .
        Invoke-Py -m ruff format --check .
        Invoke-Py -m mypy .
    }
    "shell" { Assert-Venv; Assert-EnvFile; Invoke-Py manage.py shell }
    default {
        Write-Host "Usage: .\make.ps1 <target>"
        Write-Host "  setup    create .venv, install Python packages, create .env"
        Write-Host "  up       migrate, then start web + worker + beat in separate windows"
        Write-Host "  web | worker | beat   start one service in this window"
        Write-Host "  migrate  apply database migrations"
        Write-Host "  test     run pytest against the local PostgreSQL"
        Write-Host "  lint     ruff + mypy"
        Write-Host "  shell    Django shell"
    }
}
