# PHASE 3 — Messenger, forms, signature, print, letters, reports, pilot

Covers requests 11, 12, 13, 15, 17, 18, 19, 20, 21, 22: Discord-like messenger, public announcement channel, voice/video/photo with limits,
shared multi-person tasks, letters, request forms and the form builder (including PDF → form), signature popup, official letterhead print,
activity log and reports, hardening and a pilot.

Prerequisite: Phases 1 and 2 are finished and their tests pass. Make a backup/commit before starting.

Before you start
1. Use **Plan mode** (Shift+Tab or `/plan`) first for every step, then approve and implement.
2. Run the steps one at a time. Read every permission request before approving it.
3. You do not need to prepare any file: the letterhead (logo, name, address, phone) is created by the admin in the UI in step 3.9.

## Files to attach in this phase

| File | Why |
| --- | --- |
| `CLAUDE.md` + `AGENTS.md` | project rules (auto-loaded) |
| `docs/common/map_00_requests_and_changes.md` | the 26 requests and scope |
| `docs/common/map_02_access_templates.md` | templates and permissions |
| `docs/common/map_03_visual_identity.md` | colors |
| `docs/common/map_05_security.md` | security rules |
| `docs/common/data_model_00_principles_settings_relations.md` | modeling rules |
| `docs/common/decisions_fa.md` | decisions 1–7, 11 are used here |
| `docs/phase3/map_messenger_announcements.md` | messenger, spaces/channels, public channel, media limits |
| `docs/phase3/map_shared_task.md` | shared multi-person task |
| `docs/phase3/map_letters.md` | letters |
| `docs/phase3/map_forms_signature_print.md` | forms, builder, PDF→form, approval path, signature, letterhead print, archive |
| `docs/phase3/map_activity_log_reports.md` | tracking and reports |
| `docs/phase3/map_kpis_risks.md` | pilot KPIs and risks |
| `docs/phase3/data_model_messenger.md` | messenger tables |
| `docs/phase3/data_model_letters.md` | letters tables |
| `docs/phase3/data_model_forms_signature_print.md` | forms, signatures, print tables |
| `docs/ui/messenger.html` | final design: messenger |
| `docs/ui/signature_popup.html` | final design: signature bottom sheet |

Already in the repo: `docs/phase1/*`, `docs/phase2/*` and the whole code base.

## Definition of done for the whole phase

- Forms, categories, letterheads and request/form visibility are all admin-editable data; a new factory can configure them without code changes.

- Supervisors and above can create spaces and channels; membership by tree, link or QR; photos, videos and voice with limits; the public
  channel is writable only by CEO and admin; extra posting permission is logged and revocable; "read" and unread list work; offline sends are not duplicated.
- Admin cannot read chat content (permission missing and RLS blocks it).
- Admin builds a form, sets category and viewers; a PDF produces a **draft** form that cannot be published without manual review;
  users find forms by search and see only the forms allowed for their role and unit.
- At final approval a signature popup opens (touch and mouse) and the form is locked with a content hash.
- Official letterhead printing is available only with permission and every print is logged.
- Letters are numbered `year/sequence` without duplicates under concurrency.
- Every request/task/form/letter has a timeline; reports have filters, PDF and Excel export; audit is immutable.
- Security hardening done; backup restore tested; pilot pack ready.

---

## STEP 3.1 — Messenger core

```text
Read @docs/phase3/map_messenger_announcements.md (9.1), @docs/phase3/data_model_messenger.md and open @docs/ui/messenger.html.

Build the messenger (Discord-like) inside the app, matching the reference design (space rail, channel list, message area, member panel):
1. Structure: space -> channels; direct messages; small groups; threads.
2. Real time with Django Channels (WebSocket, session authentication); recovery of missed messages after a disconnect;
   idempotent sending with `client_uuid`.
3. Message features: replies, @mentions, reactions, pin, edit and soft delete keeping the previous version, read receipts, search,
   mute and "do not disturb", silent outside working shift (except urgent).
4. Fill the dashboard "personal messages" placeholder from phase 2 through the interface that was left for it.
5. RLS on all chat tables.
Tests: reconnect recovery, duplicate send, non-member cannot read, 200 concurrent messages.
Stop when done and summarize.
```

## STEP 3.2 — Channel permissions and transparent supervisor

```text
Read @docs/phase3/map_messenger_announcements.md (9.1) and @docs/common/map_02_access_templates.md.

1. Any person at supervisor level or above can create spaces and channels. The channel owner adds/removes members and assigns roles
   (channel admin, member, read-only). Members can be picked from the org tree (a whole unit with one tap) and invited by link or QR
   (reuse the invite-link service from phase 1).
2. Transparent supervisor: the direct upstream of the channel owner can see the channel and the members see a visible banner saying so
   (copy the Persian text from the design: «ناظر شفاف: …»).
3. Admin must NOT be able to read chat content: no permission and an RLS policy that blocks it. Add a test with raw SQL.
Stop when done and summarize.
```

## STEP 3.3 — Media in chat

```text
Read @docs/phase3/map_messenger_announcements.md (9.3) and the file service from phase 1.

Photos, video, voice and files in chat. Limits from `settings` (defaults: video 30 seconds / 25 MB, voice 3 minutes / 5 MB, photo 10 MB, file 10 MB).
Client-side image compression, upload progress, automatic resume after a connection drop, server-side validation and re-encoding with ffmpeg,
simple in-page players, voice recording with MediaRecorder (small vanilla JS). Nightly Celery job deletes expired media according to retention
(text stays). Show the limits note under the composer exactly as in the design.
Tests: oversize, wrong type, corrupted file, retention job.
Stop when done and summarize.
```

## STEP 3.4 — Public announcement channel

```text
Read @docs/phase3/map_messenger_announcements.md (9.2).

Public channel: everyone reads; only CEO and admin write; table `announcement_posters` grants temporary or permanent posting permission with
audit logging; a grantee cannot grant to someone else. Announcements have a level (normal / important / urgent), optional "requires read confirmation",
a read / unread list, automatic reminders for unread, targeting by units. Comments are closed unless enabled.
Dashboard card «اعلان عمومی» with «خواندم» uses this service.
Tests: ordinary user cannot post, revoked grant stops working, reminder job, unread list.
Stop when done and summarize.
```

## STEP 3.5 — Shared multi-person task

```text
Read @docs/phase3/map_shared_task.md and @docs/phase3/data_model_messenger.md.

Shared task: creation, suggested members, approval by the members' supervisors, then a dedicated page (summary, members, each member's work,
chat channel, files, progress bar). Each member sets the status of his/her own part; the creator closes it; the supervisors of members see it read-only.
Create the dedicated chat channel automatically and finish the connection point left in phase 2.
Tests: a member cannot join without approval; read-only for supervisors; status per member.
Stop when done and summarize.
```

## STEP 3.6 — Form library, categories and "submit a request" page

```text
Read @docs/phase3/map_forms_signature_print.md (11.1, 11.2) and @docs/phase3/data_model_forms_signature_print.md.

Form library and categories: categories, keywords, owner unit, confidentiality, `form_visibility` (unit, post, template, person), approval path.
Page «ثبت درخواست»: a large search box using the Persian-aware search from phase 1, tabs «پراستفاده», «واحد من», «همه»; only forms allowed for the user's role and unit;
"recent" and "favorites". Admin pages to manage categories and visibility.
Tests: a user never sees or opens a form outside their visibility (check the URL directly too).
Stop when done and summarize.
```

## STEP 3.7 — Form builder, versions and PDF/image → draft form

```text
Read @docs/phase3/map_forms_signature_print.md (11.3) and @docs/phase3/data_model_forms_signature_print.md.

1. Drag-and-drop form builder for admin (small JS with Alpine/vanilla): field types from section 11.3, required, steps (one step = one page),
   conditional display; schema stored as jsonb; every publish creates an append-only `form_version`; editing creates a new version;
   old submissions open with their own version.
2. Build from PDF or image: upload, process in a sandboxed worker; for text PDFs extract boxes and text (pdfplumber); for images run Persian OCR
   locally on our server; the result is ONLY a draft — it cannot be published without admin edit and confirmation; show a side-by-side view
   of the original and the preview. Say honestly in the UI that automatic detection may be incomplete (Persian text from the design/spec).
3. Tests: editing creates a new version and old submissions still render; draft cannot be published without review.
Stop when done and summarize.
```

## STEP 3.8 — Filling forms, approval path and signature popup

```text
Read @docs/phase3/map_forms_signature_print.md (11.4, 11.5) and open @docs/ui/signature_popup.html.

1. Filling: one question or a small group per page, automatic draft save, offline with `client_uuid`, photo/video/voice attachments.
2. Approval path: first suggestion "send to my direct upstream" with «ارسال» and «نه», then the form's allowed list; notifications without content;
   «دیدم», «تأیید», «رد با توضیح»; multi-step paths; delay follow-up with the generic escalation engine from phase 2.
3. Signature popup (bottom sheet) exactly like the reference: canvas drawn with pointer events (touch, pen, mouse), «پاک کردن», reject empty or very short signatures,
   PIN confirmation again; then lock the form, store the signature image, person, time, device and `content_hash` (SHA-256 of canonicalized content);
   show a "digital fingerprint" in the archive. The requester always signs; approvers sign only if the form has `requires_approver_signature`.
4. Tests: a locked form cannot be changed (also via API), empty signature rejected, hash changes if content changes.
Stop when done and summarize.
```

## STEP 3.9 — Official letterhead print

```text
Read @docs/phase3/map_forms_signature_print.md (11.6).

Official print/PDF: the button exists only for holders of `print.official` (and the form's own allowed list). Letterhead comes from `letterheads`.
Build an admin UI for it (nothing hard-coded): upload logo, name, address, phone, fax, website, footer text; several letterheads (per unit or affiliated company) with one default;
live preview; a letterhead can be exported/imported with the other configuration. If no letterhead exists yet, show a clear message and an admin link instead of failing.
Then generate the PDF with Playwright (headless Chromium) in a Celery worker so Persian text renders correctly:
logo, number, Jalali date, form content, signatures, and a verification QR that opens a public page showing only «معتبر است» (valid) with minimal info.
Add a small watermark with the printer's name and time; write `print_logs` and an activity event. Ordinary users must not get the button or the
official PDF (the API must refuse too). Put 10 sample forms (leave, overtime, spare-part request, ...) in the `tile_factory` starter pack as ordinary editable forms, and use a sample letterhead only in tests.
Tests: unauthorized API access, every print logged, QR verification page.
Stop when done and summarize.
```

## STEP 3.10 — Letters

```text
Read @docs/phase3/map_letters.md and @docs/phase3/data_model_letters.md.

Letters: inbox (received, sent, referred, archived); create with an official template and letterhead; numbering `year/sequence` (e.g. 1405/0012) with a lock
so concurrent creation never produces duplicates; carbon copy; confidentiality and urgency; reply deadline; actions «دیدم», reply, refer with note, archive;
the sender sees who saw it and when; signature with the same popup as forms; printing only with permission; secretariat role registers incoming letters with a scan;
notifications without content; deadline follow-up through the generic escalation engine. Connect the dashboard letters card.
Tests: concurrent numbering, confidential letter access, deadline escalation.
Stop when done and summarize.
```

## STEP 3.11 — Archive, timeline and reports

```text
Read @docs/phase3/map_forms_signature_print.md (11.7) and @docs/phase3/map_activity_log_reports.md.

1. Archive: search, filters, access by confidentiality, every view recorded in `record_views`.
2. Timeline per request, task, form and letter built from `activity_events`, showing the waiting time at each step.
3. Reports (section 14.2): request status, response time, shift handover, person history, forms and letters, system activity. All with correct visibility,
   Jalali date filters, PDF and Excel export, links from every number to the record, scheduled sending (`report_schedules`).
4. Pages «سابقه من» and «چه کسی سابقه مرا دید».
Tests: visibility of reports per template, export content, record_views written.
Stop when done and summarize.
```

## STEP 3.12 — Hardening, backup and pilot pack

```text
Read @docs/common/map_05_security.md and @docs/phase3/map_kpis_risks.md.

1. Nightly Celery job that verifies the audit hash chain and reports any mismatch.
2. Encrypted nightly backup (keep 30 copies) and a real restore test script; simple server health monitoring.
3. Hardening: dependency scan and leaked-secret scan in CI, security headers (CSP, HSTS, etc.), rate limiting, an RLS audit script that lists tables without policies,
   penetration-test scenarios, and a report for an external penetration test.
4. Pilot pack: sample data, a one-page guide for workers and supervisors (Persian, in `docs_fa/pilot_guide.md`, UTF-8), a short feedback form,
   and the KPI measurements from the map.
Stop when done and summarize.
```

## STEP 3.13 — Final review

```text
Review the project against the "Definition of done" lists of phases 1, 2 and 3.
Run pytest, ruff, mypy, the RLS audit script and `docker compose up`. Produce an English PASS/FAIL checklist with evidence.
List risks and anything postponed. Do not change code unless I ask.
Write a Persian summary for the factory owner to `docs_fa/final_summary.md` (UTF-8).
```
