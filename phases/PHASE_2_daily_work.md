# PHASE 2 — Daily work: requests, tasks, dashboard, shift handover

Covers requests 9, 10, 14, 16, 25, 26 (and part of 22): big quick-report buttons, supervisor approval and referral,
assigned-task list with seen / can't do / done, "my dashboard", duties, "my colleagues", shift handover with delay recording,
notifications, offline queue.

Prerequisite: Phase 1 is finished and its tests pass. Make a backup/commit before starting.

Before you start
1. Start Claude Code in **Plan mode** (Shift+Tab or `/plan`) for each step, read the plan, then approve it and let it implement.
2. Run the steps one at a time. Read every permission request before approving it.
3. You do not need to prepare any file: request types are created and edited by the admin in the UI. The tile-factory suggestions in `starter_packs/` are optional.

## Files to attach in this phase

| File | Why |
| --- | --- |
| `CLAUDE.md` + `AGENTS.md` | project rules (auto-loaded) |
| `docs/common/map_00_requests_and_changes.md` | the 26 requests and scope |
| `docs/common/map_01_vision_ux_rtl.md` | UX rules |
| `docs/common/map_02_access_templates.md` | templates and permissions |
| `docs/common/map_03_visual_identity.md` | colors, status styles |
| `docs/common/data_model_00_principles_settings_relations.md` | modeling rules, settings |
| `docs/common/decisions_fa.md` | decisions (8, 9, 10 are used here) |
| `docs/phase2/map_home_dashboard.md` | worker home page and "my dashboard" |
| `docs/phase2/map_request_and_task_flow.md` | request → approval → assign → seen/can't/done; reassign; delay follow-up |
| `docs/phase2/map_duties_and_colleagues.md` | general duties and "my colleagues" |
| `docs/phase2/map_shift_handover.md` | shift handover, timing, delay recording |
| `docs/phase2/map_notifications.md` | notification rules |
| `docs/phase2/data_model_requests_tasks.md` | request and task tables |
| `docs/phase2/data_model_collaboration.md` | colleagues, duties tables |
| `docs/phase2/data_model_shift_followup.md` | shift, handover, escalation, delay tables |
| `docs/ui/worker_home.html` | final design: worker home page |
| `docs/ui/my_dashboard.html` | final design: my dashboard |
| `starter_packs/tile_factory/request_types.csv` | optional sample request types (editable in the admin UI) |

Already in the repo from Phase 1 (no need to attach again): `docs/phase1/*` and the whole code base.

## Definition of done for the whole phase

- Request types, home buttons, shifts, holidays, escalation times and duties are all created and edited by the admin in the UI; a new factory can set them up without code changes.

- From a service worker's home page, submitting "درخواست تعمیر" takes 3 taps.
- The request goes to the unit supervisor; approve and reject work. After approval the supervisor can refer to
  the responsible person, worker, repairer or all.
- The receiver can press "مشاهده کردم", "نمی‌توانم" (with a reason and re-assign to someone else) and "انجام و تکمیل شد".
  The requester confirms and the request closes.
- More than 3 re-assignments returns the task to the supervisor.
- Offline: a request created without internet stays in a queue and is sent later exactly once.
- Delays show red in the dashboard; the escalation ladder works with a fake clock in tests.
- Shift handover: a member sees open tasks automatically, writes notes, presses "پایان شیفت"; the next shift presses "خوانده شد";
  every step sends notifications; if skipped, the supervisor is warned and the delay is recorded on the person, who is told about it;
  the supervisor can mark it "followed up" or "excused with reason".
- `pytest`, `ruff`, `mypy` clean.

---

## STEP 2.1 — Data model and request types

```text
Read @AGENTS.md, @docs/phase2/data_model_requests_tasks.md, @docs/phase2/data_model_collaboration.md,
@docs/phase2/data_model_shift_followup.md, @docs/common/data_model_00_principles_settings_relations.md,
@docs/phase2/map_home_dashboard.md (section 6.1) and @starter_packs/tile_factory/request_types.csv (sample only).

1. Implement all tables of the three data-model files as Django models and migrations in the apps work, shift and org/core as appropriate.
   Same rules as before: soft delete, transaction + activity event for changes, RLS for visibility (use the helper from phase 1).
2. `request_types` (admin-managed, nothing hard-coded): create / edit / disable / reorder types; icon, responding unit, due time by priority,
   whether approval is required (default yes; a type such as "incident" may go without approval). Provide CSV/Excel import and export of request types
   (with preview) and loading from the starter pack via `load_starter_pack` (step 1.7). A fresh install with the empty pack has zero request types and the admin sees an
   empty state explaining how to add the first one.
3. Admin pages to manage per-post home-page buttons (`home_buttons`, max 6 per post) and to copy a post's buttons to other posts.
Stop when done and summarize.
```

## STEP 2.2 — Worker home page and 3-tap request submission

```text
Read @docs/phase2/map_home_dashboard.md (6.1) and open @docs/ui/worker_home.html.

Build the worker home page exactly like the reference design (same layout, Persian texts, colors, sizes):
- Header with greeting, post, shift, Jalali date and notification bell with a counter.
- "گزارش سریع": big buttons (>= 88px high) read from the post's `home_buttons`; the incident button is red.
- "کارهای واگذارشده به من" with task cards (built in step 2.4 — render a placeholder component now) and "my request statuses".
- Bottom navigation.
Submission in 3 taps: type (the button) -> place or device (list or QR scan) -> optional photo/voice/short video + one sentence ->
priority with colored buttons (normal / important / urgent) -> send. After sending show: «درخواست شما نزد سرپرست واحد است».
Use the file service for media. Keep JavaScript small. Add tests for the view, permissions and the 3-tap flow (client test that counts steps).
Stop when done and summarize.
```

## STEP 2.3 — Request state machine, supervisor approval and referral

```text
Read @docs/phase2/map_request_and_task_flow.md (section 7.1) and @docs/phase2/map_home_dashboard.md (6.2).

1. Implement the request lifecycle as an explicit state machine with an allowed-transition table:
   submitted -> (rejected | approved) -> assigned -> seen -> in_progress -> (cannot_do | completed) -> requester_confirmed -> closed.
   Every transition: permission check, `activity_events` row, notification creation, all in one transaction. Illegal transitions are rejected and tested.
2. Supervisor = direct upstream or his/her delegate. If the requester is a supervisor, approval goes to his/her own upstream.
   An incident report may skip approval if the request type allows it.
3. Approval-and-referral screen: after approving, the supervisor chooses responsible / worker / repairer / all.
   Suggest people from the request type's responding unit with role labels; multi-select and "all".
4. Requester gets status updates and the final confirm/close action; rejection requires a reason.
5. Tests: illegal transitions, assignment without approval impossible, delegate approval, requester-is-supervisor path.
Stop when done and summarize.
```

## STEP 2.4 — Task cards: seen, can't do (re-assign), done

```text
Read @docs/phase2/map_request_and_task_flow.md (sections 7.2 and 7.3) and @docs/ui/worker_home.html, @docs/ui/my_dashboard.html.

1. "Assigned to me" task cards with three big actions: «مشاهده کردم» (seen), «نمی‌توانم» (can't do), «انجام و تکمیل شد» (done).
   Button heights >= 56px, text >= 16px, same look as the reference.
2. «نمی‌توانم» opens a bottom sheet asking for a reason and offering suggested people to re-assign to, or "return to supervisor".
   `reassign_count` is capped at 3; after that the task returns to the supervisor automatically.
3. Seen / done / can't-do timestamps are stored and visible to the requester and supervisor.
4. Tests: re-assign cap, return to supervisor, double press idempotency.
Stop when done and summarize.
```

## STEP 2.5 — Escalation and delay engine (reused for approvals and handovers)

```text
Read @docs/phase2/map_request_and_task_flow.md (section 7.4), @docs/phase2/map_shift_handover.md (12.3), @docs/phase2/data_model_shift_followup.md
and @docs/common/decisions_fa.md (decision 9, alert times).

Build ONE generic escalation engine used by tasks, approvals and shift handovers:
1. Tables `escalation_rules`, `escalation_log`, `delay_records` as in the data model. Times come from `settings`
   (defaults: task reminder 30 minutes, supervisor alert 2 hours, urgent 30 minutes; handover times from decision 9).
2. A Celery beat job every minute: finds overdue items, sends reminders, escalates up the ladder to the next upstream, writes `delay_records`
   and `escalation_log`, and marks the task "delayed".
3. The engine must accept an injectable clock so tests can use a fake time.
4. Tests with a fake clock: reminder, supervisor alert, next-upstream escalation, no duplicate alerts on repeated runs, excused delay.
Stop when done and summarize.
```

## STEP 2.6 — Notifications

```text
Read @docs/phase2/map_notifications.md and @docs/common/map_05_security.md.

Build the notification service: in-app list (bell page with unread counter), Web Push (VAPID; implementation behind an interface),
and SMS only for urgent events through the SmsProvider from phase 1. Notification text must NEVER contain sensitive content
(no message/letter content, no personal data) — only "you have a new task" style text with a link. Per-user mute / quiet hours
(except urgent). Celery sending with retry. Tests for the no-sensitive-content rule and quiet hours.
Stop when done and summarize.
```

## STEP 2.7 — My dashboard

```text
Read @docs/phase2/map_home_dashboard.md (6.2) and open @docs/ui/my_dashboard.html.

Build "داشبورد من" like the reference design: three stat tiles (today / delayed / follow-up), "در انتظار تأیید من" with one-tap approve for supervisors,
delayed tasks (red card), today's tasks (including permanent duties), personal messages, public announcement with "خواندم", "همکاران من".
Messages, announcements and letters cards are placeholders fed by an interface that phase 3 will implement.
The page must be a single long mobile page (390px) and also fine on desktop. All counts come from the database with correct visibility (RLS).
Stop when done and summarize.
```

## STEP 2.8 — Duties and "my colleagues"

```text
Read @docs/phase2/map_duties_and_colleagues.md and @docs/phase2/data_model_collaboration.md.

1. General duties (section 8.1): duty templates per post; page "وظایف من"; a supervisor defines and edits duties for a post or a subordinate
   only within his/her own branch; each duty has a recurrence; the user presses "دیدم" (`duty_acks`); duties without an acknowledgement are reported
   to the supervisor; versioning of duties.
2. My colleagues (section 8.3): request to add a colleague via search, link or QR (reuse invite links from phase 1); supervisor approval
   (and the other unit's supervisor when it is another unit); shortcuts for message and referral (message shortcut is a placeholder until phase 3).
3. Tests: branch limits, acknowledgement report, approval flow for cross-unit colleague.
Stop when done and summarize.
```

## STEP 2.9 — Shift handover

```text
Read @docs/phase2/map_shift_handover.md, @docs/phase2/data_model_shift_followup.md and @docs/common/decisions_fa.md (decision 9).

1. Shift definitions (`shifts`) and assignment to people (admin); "active and next shift of each unit", including shifts that cross midnight and holidays (Jalali calendar with official holidays).
2. Page "تحویل شیفت من": automatic list of open items (assigned tasks and requests, open items from the previous shift) + manual items;
   a text or voice note per item; big button «پایان شیفت». After submit, create the handover and notify the next shift and the supervisor.
3. Page "تحویل دریافتی": a summary at shift start with the button «خوانده شد». Until pressed, show a permanent banner on the home page.
4. Supervisor reviews and approves the whole-shift handover form.
5. Follow-up with the generic escalation engine: reminder 30 minutes before shift end, supervisor alert at the end, `delay_records(handover_late)`
   with a notification to the person himself, a 15-minute window for "read" with `read_late`, escalation to the next upstream. Times from `settings`.
6. The supervisor can mark any item «پیگیری شد» or «با دلیل» (excused with a reason). Everything is logged.
7. Page "سابقه تأخیرهای من" for each person.
8. Tests with a fake clock: night shift, absent person, unresponsive supervisor, person with several posts.
Write a Persian table "who receives which notification and when" to `docs_fa/handover_notifications.md` (UTF-8). Reply to me in English.
Stop when done and summarize.
```

## STEP 2.10 — Offline queue

```text
Read @docs/common/map_04_devices_tech.md (offline section) and @AGENTS.md rule 8.

Implement offline-first writes for: submitting a request, "seen", "done", "can't do", and shift handover.
Client: service worker + IndexedDB queue; each item carries a unique `client_uuid`; UI shows «در انتظار ارسال» and «ارسال شد»;
auto sync when online. Server: idempotent endpoints keyed by `client_uuid` (a duplicate send creates no second record) and conflict rules
(e.g. a task that was re-assigned while the user was offline). Keep JavaScript small and vanilla.
Tests: duplicate delivery, out-of-order delivery, conflict case.
Stop when done and summarize.
```

## STEP 2.11 — Phase 2 review

```text
Review the project against the "Definition of done" list of phase 2 in @phases/PHASE_2_daily_work.md.
Run pytest, ruff and mypy. Produce an English PASS/FAIL checklist with evidence and a list of what is intentionally postponed to phase 3.
Do not change code unless I ask. Write a Persian summary for the factory owner to `docs_fa/phase2_summary.md` (UTF-8).
```
