## ۳. افراد (درخواست‌های ۵، ۶، ۲۳)

**`persons`**

| فیلد | نوع | توضیح |
| --- | --- | --- |
| employee_code | text unique | شناسه پرسنلی |
| first_name, last_name | text | |
| national_id_enc | bytea, null | رمزنگاری‌شده |
| phone | text | شماره تماس |
| photo_file_id | fk files, null | |
| shift_id | fk shifts, null | |
| hire_date | date | |
| external_source, external_id | text | منبع منابع انسانی |
| phone_visibility | enum | `all`, `chain` (تنظیم ادمین) |
| account_type | enum | `internal`, `external` (نماینده، ویزیتور) |
| status | enum | `active`, `inactive`, `pending` |

**`person_positions`**: `person_id`، `position_id`، `is_primary`، `starts_on`، `ends_on`. یک فرد چند پست می‌تواند داشت.

**`shifts`**: `name` (الف، ب، ج، روزکار)، `start_time`، `end_time`، `crosses_midnight`.

**`delegations`** (جانشین): `position_id`، `delegate_person_id`، `from_at`، `to_at`، `set_by`.

**`import_jobs`**: `source` (`api`, `file`, `manual`)، `mapping` (jsonb)، `status` (`preview`, `applied`, `failed`)، `stats` (jsonb)، `created_by`، `applied_at`.
**`import_rows`**: `job_id`، `raw` (jsonb)، `action` (`create`, `update`, `skip`, `error`)، `error_text`.
**`bulk_operations`**: `actor_id`، `kind` (`set_superior`, `set_shift`, `move_unit`)، `filter` (jsonb)، `changes` (jsonb، شامل قبل و بعد برای هر فرد)، `applied_at`، `undo_until`، `undone_at`.
