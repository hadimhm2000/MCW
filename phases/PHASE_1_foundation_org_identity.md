# PHASE 1 — Foundation, Organization, People, Login

Covers requests 1–8, 23, 24 of the product map (role tree, editable roles, add roles, create upstream in place,
HR import, bulk assignment, MFA, login SMS notice, profile and search, invite links and QR).

Before you start
1. Put `CLAUDE.md`, `AGENTS.md` and the `docs/` folder at the repo root as delivered. Make a backup copy of the folder and run `git init` + a first commit.
2. Start Claude Code in the repo root (`claude`). Press **Shift+Tab** (or type `/plan`) to use **Plan mode** first, read the plan, then approve it and let it implement.
3. Run the steps below **one at a time**. Read every permission request before approving it.

## Files to attach in this phase

Attach with `@` in the prompt (the step prompts already list them).

| File | Why |
| --- | --- |
| `CLAUDE.md` + `AGENTS.md` | project rules (auto-loaded; CLAUDE.md imports AGENTS.md) |
| `docs/common/map_00_requests_and_changes.md` | the 26 requests and scope |
| `docs/common/map_01_vision_ux_rtl.md` | UX rules, Persian/RTL rules |
| `docs/common/map_02_access_templates.md` | the 8 permission templates and post→template table |
| `docs/common/map_03_visual_identity.md` | colors and status styles |
| `docs/common/map_04_devices_tech.md` | devices, PWA, SMS, offline |
| `docs/common/map_05_security.md` | security rules |
| `docs/common/data_model_00_principles_settings_relations.md` | modeling rules, settings, relations, integrity rules |
| `docs/common/decisions_fa.md` | proposed answers to open decisions |
| `docs/phase1/map_org_structure.md` | org tree, role edit, add-role wizard, safety, scope, shifts |
| `docs/phase1/map_people_profile_invites.md` | HR import, bulk assign, profile/search, invite links/QR |
| `docs/phase1/map_login_identity.md` | PIN login, MFA (none/SMS/TOTP), login SMS notice |
| `docs/phase1/data_model_org.md` | org tables |
| `docs/phase1/data_model_people.md` | people tables |
| `docs/phase1/data_model_login_identity.md` | login/MFA/invite tables |
| `docs/phase1/data_model_notifications_files.md` | notifications and files tables |
| `docs/phase1/data_model_activity_log.md` | activity_events table |
| `docs/ui/org_tree_original_reference.html` | the original org-tree page to mirror (behavior + tree data) |
| `docs/ui/org_tree_and_new_role.html` | final design: tree page + "new role" wizard panel |
| `docs/ui/worker_home.html`, `docs/ui/my_dashboard.html` | style reference only (components, tokens) |
| `starter_packs/README.md`, `starter_packs/tile_factory/demo_people.csv` | optional sample data and fake people for tests (no real files are required from you) |

## Definition of done for the whole phase

- **Any factory:** on a fresh install with the `empty` starter pack, the setup wizard creates the first admin and the admin can build the whole org tree,
  people, settings and logo in the UI. Nothing factory-specific is in the code. Org tree and settings can be exported and imported (JSON/Excel).

- A test user with the "executive" template cannot read other people's data, even with raw SQL (RLS test passes).
- The org tree page works exactly like `org_tree_original_reference.html`: first two levels open, "open all" / "close all",
  "N posts" counters, keyboard (Enter/Space), `aria-expanded`.
- A new role can be created and, in the same wizard, a missing upstream post can be created; both appear in the tree
  together, and if anything fails neither is created. Loops in the tree are rejected.
- Excel/CSV import shows a preview and applies nothing until confirmed. Bulk assignment of 50 people works with preview and undo.
- Persian search for "محمد" finds both "مُحمّد" and "محمد" (and handles ی/ي, ک/ك, half-space).
- MFA: user can choose none / SMS / authenticator and change it; CEO and admin cannot choose none;
  every new session sends an SMS with Jalali date/time and a "it wasn't me" link that locks the account;
  invite links work once and only within 24 hours.
- `pytest`, `ruff`, `mypy` are clean. `docker compose up` starts everything.

---

## STEP 1.1 — Project skeleton and tooling

```text
Read @AGENTS.md, @docs/common/map_04_devices_tech.md and @docs/common/map_05_security.md.

Create the Karghahyar project from scratch:
1. Django 5 project `karghahyar` with apps: core, org, identity, work, shift, chat, forms, letters, reports
   (only core/org/identity will be filled in this phase; create the others as empty apps). Put a `docs_fa/` and `docs/` folder in place if missing.
2. Settings read from environment variables (django-environ or plain os.environ). Separate dev and prod settings.
3. docker-compose.yml with services: web (ASGI via Daphne or Uvicorn), worker (Celery), beat (Celery beat), postgres, redis, minio.
   Add a Makefile with: up, down, migrate, test, lint, shell.
4. Tooling: ruff, mypy (django-stubs), pytest + pytest-django, pre-commit config. A single `pytest` run must work against a real PostgreSQL service.
5. A /health endpoint and a README with setup steps (English).
6. **Docker-free development mode for Windows** (my computer cannot run Docker Desktop): write `docs/windows_no_docker.md` with step-by-step instructions to run
   PostgreSQL, Redis (or a Windows-compatible Redis such as Memurai), the Django server, Celery and Celery beat natively on Windows; add `.env.windows.example`
   and a `make.ps1` script with the same commands as the Makefile (up, migrate, test, lint, shell). For MinIO add a settings switch so local development can use a
   local-disk file backend (`FILE_STORAGE=local`) while production uses MinIO. Keep PostgreSQL (never SQLite): Row-Level Security needs it.
   Do not change the production Docker setup. Ask before installing anything on my computer.

Do not build any feature yet. When done, summarize and stop.
```

## STEP 1.2 — Core and organization data model

```text
Read @AGENTS.md, @docs/common/data_model_00_principles_settings_relations.md, @docs/phase1/data_model_org.md,
@docs/phase1/data_model_people.md, @docs/phase1/data_model_login_identity.md, @docs/phase1/data_model_notifications_files.md,
@docs/phase1/data_model_activity_log.md and @docs/phase1/map_org_structure.md (sections 3.1 and 3.2).

Implement all tables of these data-model files as Django models with migrations (apps: core, org, identity).
Rules:
- Soft delete only (`is_active`, `deleted_at`). No cascading hard deletes of business data.
- Use `position_paths` as a closure table (ancestor, descendant, depth) and maintain it in a service function
  (`org/services.py`) on create/move/deactivate of a position. Add a DB-level protection against loops.
- A `settings` table (key, value jsonb, scope) with typed helper `get_setting(key)`.
- Use jsonb where the data model says so. Add indexes for every foreign key and for search fields.
- Use English model/field names exactly as in the data-model files.
List any ambiguity you found before coding, and wait for my answer if it blocks you.
When done, run migrations and tests, summarize and stop.
```

## STEP 1.3 — Permissions and the 8 templates

```text
Read @docs/common/map_02_access_templates.md, @docs/common/map_05_security.md and @AGENTS.md.

Implement the permission system:
1. Tables/models: permissions, permission_templates (the 8 templates: executive, expert, supervisor, head, manager, secretariat, upstream, admin),
   template→permission mapping, per-person extra grants/revocations (with expiry and reason).
2. Seed only the SYSTEM data: the permission codes and the 8 templates (data migration or management command `seed_permissions`). The default post→template table of section 15 is factory data and goes into the starter pack in step 1.7; the admin must be able to change which template a post uses in the UI.
3. A decorator `@require_permission("code")` and a DRF permission class + a view mixin. Default is DENY. Raise 403 with a safe message.
4. A service `can(person, permission, obj=None)` used by both views and templates.
5. Tests: deny by default; each template gets exactly its permissions; revocation wins over grant; expired grants stop working;
   a test that walks all URL patterns and fails if any view has no permission declaration (explicit `public` marker allowed for login and health).
Stop when done and summarize.
```

## STEP 1.4 — Row-Level Security and activity log

```text
Read @docs/phase1/map_org_structure.md (section 3.6 scope), @docs/phase1/data_model_activity_log.md, @docs/common/map_05_security.md, @AGENTS.md.

1. Row-Level Security in PostgreSQL for visibility scopes: self, shift, branch, management, all — based on `position_paths`
   and the current person. A Django middleware sets a transaction-local DB variable (`SET LOCAL app.person_id = ...`) on every request
   and for every Celery task. Create the RLS policies by migration for the tables that need them in this phase (people, positions, assignments).
   Provide a helper to register RLS for future tables.
2. Use a DB role that is NOT the table owner for the app, so RLS cannot be bypassed.
3. Test that proves: an "executive" user cannot see other people's rows even with raw SQL through the app connection;
   a supervisor sees only their branch; admin scope follows the template.
4. `activity_events`: append-only (no UPDATE/DELETE — enforce with a DB trigger), with `hash` and `prev_hash` (hash chain over canonical JSON).
   A helper `log_event(...)` that writes inside the caller's transaction. Add a function that verifies the chain.
5. Tests for tamper detection and for trigger-based immutability.
Stop when done and summarize.
```

## STEP 1.5 — File service

```text
Read @docs/phase1/data_model_notifications_files.md, @docs/common/map_05_security.md, @AGENTS.md.

Build the file service (app core): upload to MinIO via django-storages, validate type and size by magic bytes (not file extension),
strip EXIF/location data from photos, compress images, create short-lived signed download URLs, limits read from the `settings` table,
virus-scan hook (interface only, no implementation), and a record table with owner, purpose, hash and retention date.
Endpoints must check permissions. Tests: wrong type, oversize file, spoofed extension, expired signed URL.
Stop when done and summarize.
```

## STEP 1.6 — Base web UI (RTL, tokens, PWA shell)

```text
Read @docs/common/map_01_vision_ux_rtl.md, @docs/common/map_03_visual_identity.md, @AGENTS.md and open @docs/ui/worker_home.html, @docs/ui/my_dashboard.html.

Build the base UI layer with Django templates + HTMX + Alpine.js (no React, no Tailwind):
1. `static/css/tokens.css` with all colors as CSS variables (light theme + dark theme via prefers-color-scheme and a data-theme attribute).
2. `base.html` with dir="rtl" lang="fa", Vazirmatn vendored in `static/fonts/`, logical CSS properties only.
3. Reusable template components (includes or template tags): primary button, secondary button, success button (green with check icon),
   danger button, card, status badge (icon + word + color), counter badge, avatar (initials), bottom navigation (Home, Tasks, Messages, Me),
   form field, modal / bottom sheet, toast, empty state.
4. Jalali calendar and Persian digits helpers (jdatetime) as template filters.
5. PWA: manifest.json, icons, service worker with an app-shell cache, offline page. (The offline write queue comes in phase 2.)
6. A style-guide page at `/dev/styleguide/` (dev only) that shows every component, light and dark.
Match the visual output of the reference HTML. Do not copy the HTML blindly: split it into components.
Stop when done and summarize.
```

## STEP 1.7 — Factory settings, setup wizard and starter packs

```text
Read @AGENTS.md (rule 11), @starter_packs/README.md, @docs/common/data_model_00_principles_settings_relations.md,
@docs/common/map_02_access_templates.md and @docs/common/decisions_fa.md.

Every factory is different, so all factory data must be editable in the UI. Build the configuration foundation:
1. Admin area "Factory settings" (UI, admin permission only): factory name, logo upload, time zone, calendar (Jalali default), weekend days, official holidays
   (add/edit/import), and ALL keys of the `settings` table grouped by topic with a description, type validation, default value, "reset to default",
   and a before/after audit entry for every change. No setting may require editing code or environment variables except secrets and infrastructure.
2. First-run setup wizard (shown only while the database has no admin): factory name and logo -> choose a starter pack (`empty` or `tile_factory`) ->
   create the first admin account (with second-factor setup) -> the CEO post -> finish and open the org tree.
3. Starter packs: a folder with JSON/CSV files (org tree, default permission template per post, request types, ...). Implement the management command
   `load_starter_pack <name>` and the wizard option. Loading must be idempotent (re-running never duplicates; show a preview/diff first).
   Create the packs `empty` and `tile_factory` in `starter_packs/` (the tile-factory org tree is generated from the original tree HTML and from the post->template
   table in the map). After loading, the data is ordinary editable data; the source code must not refer to any tile-factory title.
   Move the "default post->template" seeding out of the permission migration: only the 8 system templates and permission codes stay system data.
4. Export/import of configuration (admin): org tree, settings, request types and (later) forms as JSON or Excel, with a preview and a validation report on import,
   so a configuration can be copied from one factory to another.
5. Tests: fresh install with the empty pack is fully usable; wizard runs once; settings changes are audited; starter pack is idempotent;
   export then import into a clean DB reproduces the same configuration; only admin can access these screens.
Stop when done and summarize.
```

## STEP 1.8 — Organization tree page

```text
Read @docs/phase1/map_org_structure.md, @docs/ui/org_tree_original_reference.html and @docs/ui/org_tree_and_new_role.html.

1. The tree comes from the database. For demo/testing, the `tile_factory` starter pack (step 1.7) holds the tree from section 3.2 of the map (units, positions,
   template per post from the section-15 table); use the original reference HTML as its source. The page must also work from an EMPTY tree, showing an empty state
   with a big button to create the first branch. Add tree export/import (Excel and JSON, with preview) to the admin edit mode.
2. Org tree page, rendered server-side: it must behave exactly like the original reference file — collapsible nodes, first two levels open,
   "open all" / "close all", keyboard support (Enter and Space), `aria-expanded`, "N posts" counter from depth >= 2,
   level 0 and 1 accent style, level 2 neutral, level 3 card style, leaves as plain text. Alpine.js only for expand/collapse.
3. Add search (post name or person), people counter per post, badges "empty" (no person) and "incomplete", and the edit mode
   (only for admin and CEO) with the buttons "+ زیرشاخه", "+ نقش", edit (pencil) — copy the look from `org_tree_and_new_role.html`.
4. Tests for the counters, permissions of edit mode, and search.
Stop when done and summarize.
```

## STEP 1.9 — Edit role and "new role" wizard with create-upstream-in-place

```text
Read @docs/phase1/map_org_structure.md (sections 3.3, 3.4, 3.5, 3.7) and @docs/ui/org_tree_and_new_role.html (right-hand panel).

1. Role editing (all fields in section 3.3): rules — permission ceiling (you cannot grant more than you have), loop prevention,
   deactivate instead of delete, before/after values written to `activity_events`.
2. "New role" wizard (5 steps from section 3.4): title and level; upstream with searchable list AND the button
   "ساخت این پست به‌عنوان بالادست" which opens a nested mini-wizard (max 2 levels deep); template with "copy from a similar role";
   people; tree preview and home-page preview. Saving all created posts happens in ONE transaction: if anything fails, nothing is created.
   Newly created posts are marked "new" and, until complete, "incomplete".
3. Shift, multi-post and delegate/substitute rules from section 3.7.
4. Tests: loop rejection, permission ceiling, two-post transaction rollback, deactivation instead of deletion, activity log entries.
Stop when done and summarize.
```

## STEP 1.10 — People: import, bulk assignment, profile and search

```text
Read @docs/phase1/map_people_profile_invites.md (sections 4.1, 4.2, 4.3). Use @starter_packs/tile_factory/demo_people.csv only as FAKE test data.

1. HR import (admin only, requires second factor): three ways — file (Excel/CSV), REST API adapter, manual single person.
   The app must NOT assume any column names: the admin uploads the factory's own file, maps its columns in the UI and can save the mapping as a reusable profile; also offer a downloadable blank Excel template generated by the app; PREVIEW with counts of new / changed / duplicate / error rows and nothing applied before final confirmation;
   auto-match post by title (otherwise the person stays in a "no post" list, with a link to create the post);
   apply inside a transaction; personnel code is the unique key; people who left the HR source become inactive (never deleted);
   national ID is stored encrypted; every sync is logged. For the API, build a generic REST adapter (URL, key, field mapping) and test it with a mock server.
2. Bulk assignment of upstream/supervisor/shift/unit transfer: filters, multi-select and "all results", Excel upload with person code + upstream code,
   preview with errors, and undo for 72 hours.
3. Profile: photo, name, personnel code, phone (with `phone_visibility`), post and unit; visible to all colleagues according to the rules in section 4.3.
4. Global Persian-aware search over name, code, title: normalize ی/ي, ک/ك, remove diacritics and zero-width non-joiner differences.
5. Tests: dirty data import, duplicate personnel codes, undo of bulk assignment, Persian search variants.
Write a short admin guide in Persian to `docs_fa/admin_guide_people.md` (UTF-8). Reply to me in English.
Stop when done and summarize.
```

## STEP 1.11 — Login, MFA, SMS notice, sessions, invite links and QR

```text
Read @docs/phase1/map_login_identity.md, @docs/phase1/map_people_profile_invites.md (section 4.4), @docs/common/map_05_security.md.

1. Basic login: personnel code + PIN. PIN hashed with argon2; temporary lockout after 5 failed attempts; rate limiting;
   error messages that do not reveal whether the code exists.
2. Optional second factor chosen by the user (settings page "تنظیمات امنیتی من"): none / SMS / authenticator.
   TOTP with QR code and 8 single-use recovery codes (stored hashed). SMS code: 6 digits, valid 2 minutes, max 5 tries.
   Changing or disabling needs the PIN and the current second factor. "Remember this device" for 30 days.
   If the user's post template is in the setting `mfa.required_templates` (default CEO, admin, official-print holders, approver-signature holders),
   the "none" option is disabled.
3. SMS gateway: an interface `SmsProvider` with a mock implementation and a place to plug an Iranian provider later.
   Send through Celery with retry/backoff; log to `sms_log` without the code content.
4. Login notice (section 5.3): on each new session send an SMS "ورود به کارگاه‌یار — Jalali date, time — device" plus an "it wasn't me" link
   (setting `sms.login_mode` = all | new_device). The link locks the account, ends all sessions and notifies admin. Page "ورودهای اخیر من" in the profile.
5. Session management: list of devices, log out everywhere, idle timeout. Shared kiosk mode: login by card/code scan, auto logout, local data wiped.
6. Invite links and QR (section 4.4): 256-bit random token, only the hash stored, single use via an atomic conditional UPDATE, 24-hour expiry,
   explicit purpose/target, revocable, list of the creator's active links, QR generation. Using a link requires login.
   Links with `needs_approval` only create a request.
7. Tests: two people racing for one link (only one succeeds), expired link, expired SMS code, bypassing the second factor, account lockout, "it wasn't me".
Write a one-page "threats and mitigations" document in Persian to `docs_fa/threats_and_mitigations.md` (UTF-8).
Stop when done and summarize.
```

## STEP 1.12 — Phase 1 review

```text
Review the whole project against the "Definition of done" list of phase 1 in @phases/PHASE_1_foundation_org_identity.md.
Run pytest, ruff and mypy and `docker compose up`. Produce a checklist in English: each item PASS/FAIL with the evidence (test name or command).
List anything intentionally postponed. Do not change code unless I ask. Write a Persian summary for the factory owner to `docs_fa/phase1_summary.md` (UTF-8).
```
