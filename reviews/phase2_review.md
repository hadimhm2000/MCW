# Phase 2 review (step 2.11)

Run on 2026-12-12 against commit 8705538, in a Linux sandbox with PostgreSQL 16 and Redis. No code was changed for this review.

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | 286 passed |
| `ruff check .` / `ruff format --check .` | All checks passed / 194 files formatted |
| `mypy .` (strict, django-stubs) | Success: no issues in 158 source files |
| `docker compose up` | NOT RUN: the sandbox cannot build images. Must be checked on a real machine. |

Steps: 2.1 06d4c56, 2.2 2bf11be, 2.3 70d1702, 2.4 3a39734, 2.5 7a61a40, 2.6 6bd3ed6, 2.7 80e1c38, 2.8 372cee0, 2.9 feb3c83, 2.10 8705538.

## Definition of done

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Request types, home buttons, shifts, holidays, escalation times and duties are created and edited by the admin in the UI; no code changes for a new factory | PASS (see note A) | `work/tests/test_request_types.py::test_fresh_install_has_no_types_and_admin_sees_empty_state`, `::test_create_edit_disable_reorder_are_audited`, `::test_import_preview_applies_nothing_then_apply`, `::test_home_buttons_ui`; `shift/tests/test_handover.py::test_shift_admin`; `core/tests/test_setup_and_config.py::test_holidays_add_edit_and_csv`; escalation minutes are settings dicts (`escalation.task`, `escalation.approval`, `escalation.duty`, `shift.reminders`) edited on «تنظیمات کارخانه», `shift/tests/test_escalation.py::test_defaults_come_from_settings`; duties `work/tests/test_duties_colleagues.py::test_duty_pages` |
| 2 | From a worker's home page, «درخواست تعمیر» takes 3 taps | PASS | `work/tests/test_home_and_submit.py::test_three_taps_from_home_to_sent` |
| 3 | The request goes to the unit supervisor; approve and reject work; after approval the supervisor refers to responsible / worker / repairer / all | PASS | `work/tests/test_request_flow.py::test_full_path_approve_refer_seen_done_confirm`, `::test_reject_needs_reason_then_requester_fixes_and_resends`, `::test_ui_approve_and_refer_to_all`, `::test_suggestions_come_from_responding_unit_with_labels`, `::test_only_the_supervisor_or_delegate_decides` |
| 4 | Receiver: «مشاهده کردم», «نمی‌توانم» (reason + re-assign), «انجام و تکمیل شد»; the requester confirms and the request closes | PASS | `work/tests/test_tasks.py::test_card_buttons_follow_status`, `::test_cant_page_lists_reasons_and_suggestions`, `::test_done_with_note_via_ui`, `::test_double_press_is_idempotent`; `work/tests/test_request_flow.py::test_full_path_approve_refer_seen_done_confirm` |
| 5 | More than 3 re-assignments return the task to the supervisor | PASS | `work/tests/test_tasks.py::test_reassign_cap_returns_to_supervisor`, `::test_return_to_supervisor`, `::test_supervisor_re_refers_returned_task` |
| 6 | Offline: a request created without internet stays in a queue and is sent later exactly once | PASS (server by tests; client by a headless check, see note B) | `work/tests/test_offline.py::test_duplicate_delivery_creates_one_request`, `::test_same_uuid_via_form_and_queue_is_one_request`, `::test_out_of_order_done_before_seen`, `::test_conflict_task_reassigned_while_offline`, `::test_handover_offline_resend` |
| 7 | Delays show red in the dashboard; the escalation ladder works with a fake clock | PASS | `work/tests/test_dashboard.py::test_counts_today_late_followup` (late cards use `kh-task--late`, red); `shift/tests/test_escalation.py::test_reminder_then_supervisor_alert`, `::test_overdue_marks_delayed_records_delay_and_escalates`, `::test_no_duplicate_alerts_on_repeated_runs`, `::test_excused_delay`; a 390 px screenshot of «داشبورد من» was checked by eye |
| 8 | Shift handover: open tasks appear automatically, notes, «پایان شیفت», next shift «خوانده شد», notifications at every step; if skipped, supervisor warned and the delay recorded on the person, who is told; supervisor can mark «پیگیری شد» or «با دلیل» | PASS | `shift/tests/test_handover.py::test_day_shift_full_cycle`, `::test_absent_person_ladder_and_excuse`, `::test_unresponsive_supervisor_reaches_unit_head`, `::test_night_shift_crossing_midnight`, `::test_person_with_several_posts`, `::test_pages`; `shift/tests/test_escalation.py::test_handover_ladder_with_repeats_and_acknowledge` |
| 9 | `pytest`, `ruff`, `mypy` clean | PASS | table above |

### Notes

- **A.** The *times* of every follow-up rule are edited in the UI (settings). The *ladder itself* (which rungs exist, their targets) is seeded data in `escalation_rules`; there is no admin page for the rules yet. Each rule can be switched off in the database (`active`).
- **B.** The browser part of the offline queue (IndexedDB queue, «در انتظار ارسال», send on `online`) was checked with a headless Chromium against a stub server: the queued item was stored offline and posted once when the connection came back. Background Sync in the service worker could not be tested headless.
- RLS added in phase 2: requests, tasks, task transfers, colleagues, handovers and their items/receipts, delay records, notifications, notification prefs, push subscriptions, duty acks, client operations.
- Tests run as the table owner (RLS bypassed); RLS itself is proven by raw-SQL tests under the app role (`work/tests/test_request_types.py::test_requests_are_protected_by_rls`, `core/tests/test_delivery.py::test_rls_hides_other_peoples_notifications`).

## Decisions taken where the spec was silent

- Places in step 2 of a request: recent places of the unit, free text, or QR (no separate places table).
- Approval follow-up times reuse the task numbers (30 min / 2 h). Duty «دیدم» follow-up: 24 h (setting `escalation.duty`).
- `Shift.works_on_holidays` was added so day-work shifts have no handover on official holidays.
- Open tasks of a handover move to the first person of the next shift who presses «خوانده شد» (TaskTransfer note «تحویل شیفت»).
- The next shift is the next shift of the same post; if nobody holds it, the next shift of the unit's shift posts.
- Same-unit colleagues are automatic; another unit needs both supervisors.
- Quiet hours: a person without a shift (or with no times) counts as on shift, so nobody silently misses notifications.

## Intentionally postponed

- Phase 3: messenger (dashboard «پیام‌های شخصی من» and the colleague «پیام» button are placeholders fed by `core/feeds.py`), public announcements with «خواندم», letters card, forms library (the «ثبت درخواست دیگر» button opens a placeholder), approvals of forms / leave / collab projects on the dashboard, delay reports by person/shift/unit (section 14), the daily morning summary.
- Collab projects (`collab_*` tables exist, no UI yet: not in the phase 2 steps).
- Admin UI for the escalation ladder structure (note A).
- Real Iranian SMS provider and real VAPID keys: interfaces and settings exist; keys go in `.env`.
- A version change of a duty does not open a second «دیدم» delay record for the same person and duty (one record per duty and person).
