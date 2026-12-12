# Karghahyar — project rules for coding agents

Shared rules for Claude Code and OpenCode. Keep this file at the repository root. Claude Code loads it through `CLAUDE.md` (which imports it).

## 1. What we are building

"Karghahyar" (کارگاه‌یار) is an internal web app (installable PWA) for a tile factory.
It is a **communication and paperwork workflow system between roles**: role tree, requests and approvals,
task assignment, shift handover, messenger, announcements, forms, signatures, letters, activity log and reports.

It must work for **any factory**: the tile factory is only the first customer. See rule 11 below.

It is **NOT** an ERP, CRM or production/factory system. Do not add production tracking, waste reduction,
inventory, accounting or anything similar.

## 2. Language and stack (fixed — do not change without asking)

- **Main language: Python 3.12+** with type hints. All business logic is Python.
- Django 5 + Django REST Framework; PostgreSQL (psycopg 3); Django Channels (ASGI, WebSocket) + Redis;
  Celery + Redis (+ celery beat); MinIO via django-storages/boto3; Playwright for Python for PDF.
- UI: Django templates + HTMX + Alpine.js. **No React, no Node backend, no Tailwind.**
  JavaScript is allowed only where the browser requires it: signature canvas, voice/video recording,
  service worker (PWA/offline queue), WebSocket client. Keep it small and vanilla.
- Security libs: argon2-cffi, pyotp (TOTP), django-axes or custom rate limiting.
- Other libs: jdatetime (Jalali), openpyxl/csv (imports), httpx, qrcode, Pillow, ffmpeg (media checks),
  pdfplumber/pypdf (PDF reading).
- Tests: pytest, pytest-django, hypothesis. Lint/type: ruff, mypy.
- Run everything with Docker Compose: `web`, `worker`, `beat`, `postgres`, `redis`, `minio`.
- Project package: `karghahyar`. Django apps: `core`, `org`, `identity`, `work`, `shift`, `chat`, `forms`,
  `letters`, `reports`. Business logic goes in `services.py` of each app, not in views.

## 3. Language rules for text

- Code, identifiers, comments, docstrings, commit messages, log messages, README: **English**.
- All **user-facing UI text is Persian (fa), right-to-left, Jalali dates, Persian digits**.
  Copy UI strings **exactly** from the HTML references in `docs/ui/`. Do not rewrite or shorten them.
- Use logical CSS properties (`margin-inline-start`, `padding-inline-end`, `inset-inline-*`, `text-align: start`).
  Never use `left`/`right` for layout.
- The spec files in `docs/` are written in Persian (UTF-8). Read them as the source of truth.
- **Reply to me in English in the terminal.** If I ask for anything in Persian (guides, summaries, manuals),
  write it to a file under `docs_fa/` (UTF-8, English file name) and do not print it in chat.
- All files are UTF-8. File names are English (ASCII letters, digits, `_`, `-`).

## 4. Hard rules (never break)

1. **Default deny.** Every view and API endpoint needs an explicit permission check. Nothing is open by default.
2. **No hard deletes** of business data. Use `is_active` / `deleted_at` (soft delete).
3. Every state change of business data runs in **one DB transaction** and writes an `activity_events` row
   in that same transaction.
4. Visibility is enforced **in PostgreSQL with Row-Level Security**, not only in Python.
   A test must prove a low-privilege user cannot read others' data even with raw SQL.
5. Never log or print PINs, OTP codes, tokens, national IDs, or message/letter content.
   National ID is stored encrypted. Invite tokens are stored only as hashes.
6. Invite links/QR: random 256-bit token, hash stored, single-use (atomic conditional update), expires in 24 hours.
7. Every status change goes through an explicit state machine (allowed-transition table).
8. Any mobile action that can be done offline carries a unique `client_uuid`; the server is idempotent on it.
9. Sensitive timings and limits come from the `settings` table (media limits, escalation minutes, retention...),
   never hard-coded.
10. Do not invent features outside the spec. If the spec is ambiguous or contradicts itself, **stop and ask me**.
    Open decisions and proposed answers are in `docs/common/decisions_fa.md`.
11. **Nothing factory-specific is hard-coded.** The org tree, posts, permission mapping per post, request types, home-page buttons,
    forms, duties, shifts, holidays, letterheads, logo, factory name, limits and times are all **data stored in the database and editable
    by an admin in the UI** (with before/after audit). The tile-factory data lives only in `starter_packs/` as optional sample data that can be
    loaded on first run or skipped. A fresh install with the `empty` pack must be fully usable. Every such configuration should be exportable
    and importable (JSON or Excel) so it can be copied to another factory.

## 5. Design tokens (from the UI reference)

Primary `#1D4ED8`, dark navy `#1E3A5F`, soft blue `#DBEAFE`, page background `#F8FAFC`, card `#FFFFFF`,
sidebar `#F1F5F9`, border `#E2E8F0`, text `#0F172A`, muted text `#64748B` (use `#475569` on `#F1F5F9`).
Status: green `#16A34A` (dark text on it), amber badge bg `#FEF3C7` text `#B45309`,
red text `#B91C1C` / bg `#FEE2E2` / border `#FECACA` / button `#DC2626` (white text). Terracotta `#C2754A` for the logo only.
Font: Vazirmatn (vendor the font files into `static/`, do not rely on a CDN in production).
Touch targets >= 48px (main worker buttons 56px, quick-report buttons 88px). Minimum text 12px.
Never show status by color alone: always color + icon + word. Provide a dark theme (CSS variables).

## 6. Working method

- Work on **one step at a time**. When a step is finished, stop and summarize in English:
  what was built, how to run the tests, what was intentionally left for later. Do not start the next step yourself.
- Before changing many files, show a short plan. Ask before running destructive commands
  (`rm -rf`, dropping databases, `git reset --hard`, force push, mass rename).
- Make small commits with clear English messages, one per logical change.
- Write tests with the code. A step is not done until its tests pass (`pytest`) and `ruff` + `mypy` are clean.
- Keep each file short and modular. Prefer boring, readable code.

## 7. Where things are

```
docs/common/   shared specs (requests list, access templates, security, tokens, data-model rules, decisions)
docs/phase1/   specs for phase 1 (organization, people, login)
docs/phase2/   specs for phase 2 (daily work: requests, tasks, shift handover)
docs/phase3/   specs for phase 3 (messenger, forms, signature, print, letters, reports)
docs/ui/       HTML design references (open index.html in a browser)
starter_packs/ optional sample data (empty pack, tile-factory pack); NOT required to run the app
docs_fa/       Persian documents written by the coding agent
phases/        the three phase prompts (not part of the app)
```
