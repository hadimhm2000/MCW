## ۹. فرم‌ها، امضا و چاپ (درخواست‌های ۱۸ تا ۲۱)

**`form_categories`**: `name`، `parent_id`، `sort_order`.

**`forms`**: `category_id`، `title`، `keywords`، `owner_unit_id`، `confidentiality` (`normal`, `limited`, `secret`)، `status` (`draft`, `published`, `archived`)، `current_version_id`، `requires_approver_signature`.

**`form_versions`**: `form_id`، `version_no`، `schema` (jsonb: مرحله‌ها، فیلدها، شروط)، `source_file_id` (PDF یا عکس اصلی)، `published_at`، `published_by`. فقط افزودنی.

**`form_visibility`**: `form_id`، `target_type` (`unit`, `position`, `template`, `person`)، `target_id`.

**`form_flows`**: `form_id`، `steps` (jsonb: ترتیب، گیرنده‌ها یا پست‌های مجاز، «تأیید» یا «دیدم»)، `default_to_direct_superior`.

**`submissions`**

| فیلد | نوع | توضیح |
| --- | --- | --- |
| form_version_id | fk | نسخه‌ای که پر شده |
| submitter_id | fk persons | |
| data | jsonb | پاسخ‌ها |
| status | enum | `draft`, `signed`, `in_review`, `approved`, `rejected`, `cancelled` |
| content_hash | text | اثر انگشت دیجیتال |
| signed_at | | |
| locked | bool | پس از امضا |
| client_uuid | uuid unique | آفلاین |

**`submission_steps`**: `submission_id`، `step_no`، `approver_id`، `decision` (`seen`, `approved`, `rejected`)، `comment`، `decided_at`، `signature_id`، `due_at`.

**`signatures`**: `person_id`، `target_type` (`submission`, `letter`, `step`)، `target_id`، `image_file_id`، `signed_at`، `device`، `content_hash`، `pin_verified` (bool). فقط افزودنی.

**`letterheads`**: `name`، `unit_id`، `logo_file_id`، `fields` (jsonb: نام، نشانی، تلفن، پاورقی)، `active`.
**`print_logs`**: `person_id`، `target_type`، `target_id`، `letterhead_id`، `at`، `watermark_text`، `qr_token`.
