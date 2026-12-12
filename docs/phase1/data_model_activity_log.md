## ۱۲. ثبت اقدام و گزارش (درخواست ۲۲)

**`activity_events`** (فقط افزودنی)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| actor_id | fk persons | |
| action | text | مثل `request.created`، `task.seen`، `form.signed`، `print.official`، `position.updated` |
| object_type, object_id | | |
| unit_id | fk | برای فیلتر دامنه |
| before, after | jsonb | |
| device, ip | | |
| prev_hash, hash | text | زنجیره هش برای تشخیص دست‌کاری |
| at | timestamptz | |

**`record_views`** (چه کسی چه چیز حساسی را دید): `viewer_id`، `target_type`، `target_id`، `at`. فرد می‌تواند ببیند چه کسی سابقه او را باز کرد.

**`report_schedules`**: `owner_id`، `report_key`، `filter`، `frequency`، `delivery`.
