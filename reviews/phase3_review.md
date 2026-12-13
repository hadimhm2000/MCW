# Final review: phases 1, 2 and 3 (step 3.13)

Run on 2026-12-13 against commit 2817796, in a Linux sandbox with PostgreSQL 16 and Redis, and on
GitHub Actions (`.github/workflows/ci.yml`, Ubuntu 24.04, PostgreSQL 16 service). No code was changed for this review.

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | 409 passed |
| `ruff check .` / `ruff format --check .` | All checks passed |
| `mypy .` (strict, django-stubs) | Success: no issues in 230 source files |
| `python manage.py rls_audit` | Passed: every table has RLS + policies or a reviewed reason (`core/rls_audit.py::ALLOWED`) |
| `pip-audit -r requirements/base.txt` | No known vulnerabilities (after the 3.12 upgrades of Pillow, cryptography, pywebpush, autobahn) |
| `gitleaks detect` | No leaks (one historic test-only key is allow-listed by commit) |
| GitHub Actions `ci` (run 49043345440, commit 2817796) | test job: success (lint, mypy, migrate, RLS audit, 409 tests); security job: success (pip-audit, gitleaks) |
| `docker compose --env-file .env.example config -q` | Valid |
| `docker compose up` | NOT RUN: the sandbox has no Docker daemon. Must be checked on a real machine. The Windows no-Docker path is documented in `docs_fa/windows_vps_deploy.md`. |

Phase 3 steps: 3.1 ffd6680, 3.2 d6d3168, 3.3 7c1b607, 3.4 a1a8dd7, 3.5 aeba263, 3.6 2c8ac83, 3.7 be6449f,
3.8 22b1005, 3.9 4415345, 3.10 51ae272, 3.11 d36c9ae (+c8d05e2), 3.12 6967a6c (+398f48a, 2817796).

## Phase 1 — Definition of done

Re-checked: every test cited in `reviews/phase1_review.md` still exists and passes.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Fresh install with `empty` pack, wizard, admin builds everything in UI, export/import | PASS | see phase 1 review, item 1 |
| 2 | Executive cannot read others' data even with raw SQL | PASS | `core/tests/test_rls.py::test_executive_sees_only_self_even_with_raw_sql` |
| 3 | Org tree page like the reference | PASS | `org/tests/test_tree_page.py::test_counters_match_reference` + template review |
| 4 | New role + missing upstream, all-or-nothing, loops rejected | PASS | `org/tests/test_roles.py`, `org/tests/test_tree.py::test_loop_is_rejected_by_database_trigger` |
| 5 | Import preview; bulk assignment with preview and undo | PASS | `identity/tests/test_people.py` (bulk tested with fewer than 50 people) |
| 6 | Persian search variants | PASS | `core/tests/test_text.py::test_variants_match` |
| 7 | MFA, login SMS + «من نبودم», invite links once / 24 h | PASS | `identity/tests/test_login.py` |
| 8 | pytest, ruff, mypy clean; `docker compose up` | PARTIAL | clean; compose validated but not started here |

## Phase 2 — Definition of done

Re-checked: every test cited in `reviews/phase2_review.md` still exists and passes. Items 1–9 stay **PASS**
(note A there: the escalation *ladder* is seeded data without an admin page; its times are settings).

## Phase 3 — Definition of done

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Forms, categories, letterheads, request/form visibility are admin-editable data; no code changes for a new factory | PASS | `forms/tests/test_library.py::test_admin_manages_categories_and_visibility`, `forms/tests/test_printing.py::test_letterhead_admin_and_default`, `::test_letterheads_and_forms_travel_with_the_configuration`, `::test_tile_factory_pack_has_editable_sample_forms` |
| 2a | Supervisors and above create spaces and channels | PASS | `chat/tests/test_messenger.py::test_supervisor_creates_channel_worker_cannot` |
| 2b | Membership by tree, link or QR | PASS | `chat/tests/test_channel_access.py::test_whole_unit_with_one_tap`, `::test_join_by_invite_link`, `::test_observer_follows_tree_changes` (QR encodes the same invite link) |
| 2c | Photos, videos, voice with limits | PASS | `chat/tests/test_media.py::test_oversize_is_refused_before_upload`, `::test_too_long_video_is_refused`, `::test_voice_resumes_and_is_reencoded`, `::test_storage_cap` |
| 2d | Public channel writable only by CEO and admin; extra posting permission logged and revocable | PASS | `chat/tests/test_announcements.py::test_ordinary_user_cannot_post`, `::test_grant_is_logged_revocable_and_not_transferable`, `::test_temporary_grant_expires` |
| 2e | «خواندم» and unread list | PASS | `chat/tests/test_announcements.py::test_read_ack_unread_list_and_reminders`, `chat/tests/test_messenger.py::test_read_receipts_and_unread` |
| 2f | Offline sends are not duplicated | PASS | `chat/tests/test_messenger.py::test_duplicate_send_stores_once`, `::test_dashboard_feed_and_offline_send`, `chat/tests/test_realtime.py::test_send_is_delivered_and_duplicate_is_ignored` |
| 3 | Admin cannot read chat content (permission missing and RLS blocks it) | PASS | `chat/tests/test_channel_access.py::test_admin_cannot_read_chat`, `chat/tests/test_chat_rls.py::test_outsider_and_admin_read_nothing` |
| 4a | Admin builds a form, sets category and viewers | PASS | `forms/tests/test_builder.py::test_builder_pages`, `::test_editing_creates_a_new_version_and_old_submissions_still_render`, `forms/tests/test_library.py::test_admin_manages_categories_and_visibility` |
| 4b | A PDF produces a **draft** form that cannot be published without manual review | PASS | `forms/tests/test_builder.py::test_pdf_import_makes_a_draft_that_cannot_be_published_without_review`, `::test_broken_file_fails_honestly` |
| 4c | Users find forms by search and see only forms allowed for their role and unit | PASS | `forms/tests/test_library.py::test_visibility_by_unit_template_and_person`, `::test_persian_search_and_tabs`, `::test_raw_sql_hides_forms_outside_visibility` |
| 5 | Signature popup (touch and mouse) and the form is locked with a content hash | PASS (popup behaviour by template/JS review: pointer events cover touch and mouse) | `forms/tests/test_submissions.py::test_sign_locks_form_and_stores_fingerprint`, `::test_hash_changes_when_content_changes`, `::test_empty_or_short_signature_and_wrong_pin_are_refused`, `::test_approver_signs_when_the_form_requires_it`; `static/js/form_fill.js` |
| 6 | Official letterhead printing only with permission; every print logged | PASS | `forms/tests/test_printing.py::test_ordinary_users_get_no_button_and_the_api_refuses`, `::test_print_is_logged_rendered_downloaded_and_verified` |
| 7 | Letters numbered `year/sequence` without duplicates under concurrency | PASS | `letters/tests/test_letters.py::test_concurrent_numbering_never_duplicates` (real threads, separate connections), `::test_sent_letters_get_year_serial_numbers` |
| 8a | Every request/task/form/letter has a timeline | PASS | `reports/tests/test_reports.py::test_request_timeline_shows_waiting_times`, `::test_letter_timeline_follows_letter_visibility`; links on request, task, form, letter and handover pages |
| 8b | Reports have filters, PDF and Excel export | PASS | `reports/tests/test_reports.py::test_jalali_filters_and_bad_dates`, `::test_excel_and_pdf_exports`, `::test_request_report_counts_only_what_the_viewer_may_see`, `::test_scheduled_reports_notify_without_content_and_email` |
| 8c | Audit is immutable | PASS | triggers on `activity_events` (UPDATE/DELETE/TRUNCATE), hash chain, `core/tests/test_hardening.py::test_audit_chain_job` (nightly verification + alert) |
| 9a | Security hardening done | PASS | `core/tests/test_hardening.py::test_security_headers`, `::test_write_rate_limit`, `::test_rls_audit_has_no_unreviewed_table`; CI dependency + secret scans; `docs/security/pentest_scenarios.md` |
| 9b | Backup restore tested | PASS | `core/tests/test_hardening.py::test_backup_keeps_n_copies_and_restore_test_really_restores` (real `pg_dump` → encrypted file → `pg_restore` into a scratch database → row counts) |
| 9c | Pilot pack ready | PASS | `docs_fa/pilot_guide.md`, pilot feedback form in `starter_packs/tile_factory/forms.json`, fake people in `demo_people.csv`, KPI report `reports/tests/test_reports.py::test_pilot_kpis` |

## CI

GitHub Actions runs lint, types, migrate + RLS audit, the whole test suite, `pip-audit` and `gitleaks` on every push.
The first two runs found real problems, which were fixed in 3.12: 50 known vulnerabilities in Pillow 12,
cryptography 46 and autobahn (upgraded), a fixed test key in a test file (removed), and a pg_dump/pg_restore
version mismatch on the runner (runner pinned to Ubuntu 24.04 with the PostgreSQL 16 client).

## Decisions taken where the spec was silent or self-contradictory

- **Reports for supervisors.** The report table says «سرپرست به بالا», but the access-template table gave «دیدن گزارش واحد»
  only from «رئیس» up. The owner decided (2026-12-13) that supervisors see unit reports by default: `report.unit` was added to
  the supervisor template (migration `org/0006_supervisor_unit_reports`), always limited to the supervisor's own scope.
- **«سابقه فرد».** Visible to the person; others need the sensitive permission «دیدن سابقه افراد» (off in every template, as the map says)
  *and* the person inside their scope. Every such view is written to `record_views` and shown on «چه کسی سابقه مرا دید».
- **System activity report** needs «گزارش ممیزی» (`audit.view`), which the admin has; the CEO gets it only if the admin grants it.
- **Forms archive** = signed forms (map 11.7), with a separate «محرمانه» tab; letters keep their own archive search (3.10).
- **Scheduled reports** are delivered as a notification that opens the live report (no data in the notification), or by e-mail with an
  Excel file to an address the owner types (only if SMTP is configured).
- **Letters:** secret letters are visible only to sender and recipients; the secretariat archive sees non-secret letters only.
- **Print «allowed list»** = permission «چاپ رسمی» *and* visibility of the document. QR tokens are stored as hashes.
- **PDF import:** Tesseract is optional; without it an image gives an empty draft. Windows has no memory limit for the sandboxed worker (timeout only).
- **CSP** keeps `'unsafe-inline'` and `'unsafe-eval'` in `script-src` because Alpine.js (standard build) and small inline scripts need them;
  everything else is locked to `'self'`.

## Risks

| Risk | Note / mitigation |
|---|---|
| `docker compose up` and the Windows service setup were not run here | Run them on the target machine; follow `docs_fa/windows_vps_deploy.md`; CI covers the code itself |
| Service-only tables without RLS (credentials, sessions, files, activity_events, …) | Listed with reasons in `core/rls_audit.py`; no view exposes them; reviewed by `rls_audit` in CI |
| CSP allows inline scripts and eval | Autoescaping is on everywhere; moving to the Alpine CSP build would remove `'unsafe-eval'` |
| Memurai licence on Windows | The free Developer edition is for development; check the licence or use Enterprise for production |
| Real SMS gateway not connected | Only the `SmsProvider` interface and a mock exist; login SMS / «من نبودم» need a real provider before the pilot |
| Persian OCR quality of imported PDFs | Manual edit is required before publishing (enforced) |
| Backups on the same server | Copy them off-server nightly (task in the deployment guide); keep `BACKUP_ENCRYPTION_KEY` off-server |
| External penetration test not done yet | Brief in `docs/security/external_pentest_brief.md` |
| Messenger at large scale | Tested with 200 concurrent messages; channel layer is Redis; no load test beyond that |

## Postponed / not built

- Admin page for the escalation ladder rungs (times are editable; rungs are seeded data).
- Link previews in chat (deliberately off: no outbound fetches).
- Real SMS provider integration, Iranian e-mail/SMS gateways.
- Load testing and the external penetration test itself.
