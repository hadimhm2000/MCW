## ۵. درخواست و کار (درخواست‌های ۹ و ۱۰)

**`request_types`**: `name`، `icon`، `responder_unit_id`، `due_hours` (jsonb: فوری، مهم، عادی)، `needs_supervisor_approval`، `big_button` (bool)، `status`.

**`requests`**

| فیلد | نوع | توضیح |
| --- | --- | --- |
| type_id | fk | |
| requester_id | fk persons | |
| unit_id | fk units | واحد درخواست‌دهنده |
| place_text | text | محل یا دستگاه (فهرست یا QR) |
| priority | enum | `normal`, `important`, `urgent` |
| description | text | |
| status | enum | `submitted`, `rejected`, `assigned`, `seen`, `in_progress`, `returned`, `done`, `closed`, `cancelled` |
| approver_id | fk persons | سرپرستِ تصمیم‌گیرنده |
| approved_at | | |
| reject_reason | text | |
| due_at | timestamptz | |
| closed_at | | |

**`tasks`** (کار ارجاع‌شده؛ هر درخواست ممکن است چند کار داشته باشد)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| request_id | fk, null | کار می‌تواند مستقل هم باشد |
| collab_id | fk, null | کار مشترک |
| title, description | text | |
| role_label | enum | `responsible`, `worker`, `repairer` |
| assigned_to | fk persons | |
| assigned_by | fk persons | |
| status | enum | `assigned`, `seen`, `in_progress`, `declined`, `done`, `closed` |
| seen_at, started_at, done_at | | |
| decline_reason | enum + text | |
| reassign_count | int | سقف ۳ |
| due_at | | |
| done_note | text | |

**`task_transfers`**: `task_id`، `from_person`، `to_person`، `reason`، `at`، `by_supervisor_return` (bool).

**`attachments`**: `owner_type`، `owner_id`، `file_id`.
