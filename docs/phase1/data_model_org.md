## ۲. ساختار سازمانی (درخواست‌های ۱ تا ۴)

**`units`** (واحد یا شاخه)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| parent_id | fk units, null | واحد بالاتر |
| name | text | مثل «پرس و خشک‌کن» |
| kind | enum | `board`, `management`, `unit`, `section` |
| sort_order | int | ترتیب نمایش |
| status | enum | `active`, `inactive` |

**`positions`** (پست)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| unit_id | fk units | واحد مالک |
| parent_position_id | fk positions, null | بالادست مستقیم؛ null فقط برای هیئت مدیره |
| title | text | عنوان |
| level | enum | `ceo`, `manager`, `head`, `supervisor`, `expert`, `staff` |
| template_id | fk permission_templates | قالب دسترسی |
| is_shift_position | bool | تحویل شیفت دارد؟ |
| is_complete | bool | ناقص‌بودن (ساخته‌شده در لحظه) |
| status | enum | `active`, `inactive` |
| home_buttons | jsonb | دکمه‌های بزرگ صفحه اصلی این پست |

**`position_paths`** (مسیر درخت): `ancestor_id`، `descendant_id`، `depth`. با هر تغییر بالادست خودکار بازسازی می‌شود. قیدها: جلوگیری از حلقه؛ فقط هیئت مدیره بدون والد.

**`position_duties`** (وظایف کلی، درخواست ۱۶)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| position_id | fk | |
| person_id | fk, null | اگر پر باشد، وظیفه فقط برای همان فرد است |
| title, description | text | |
| frequency | enum | `daily`, `weekly`, `monthly`, `shift_start`, `shift_end`, `none` |
| needs_approval | bool | |
| version | int | نسخه |
| set_by | fk persons | سرپرستی که تعیین کرده |
| status | enum | |

**`duty_acks`**: `duty_id`، `person_id`، `version`، `seen_at` (دکمه «دیدم»).

**`permission_templates`**: `name`، `base_scope` (`self`, `shift`, `branch`, `management`, `all`)، `permissions` (jsonb از فهرست مجوزها)، `is_system`.

**`permissions`** (فهرست ثابت مجوزها): `key` مثل `request.approve`، `print.official`، `announce.public.post`، `forms.build`، `people.import`، `bulk.assign`، `audit.view`، `memo.view_person`؛ `sensitive` (bool).

**`position_changes`**: ثبت هر تغییر ساختار با `actor_id`، `object`، `before`، `after`، `at` (علاوه بر ممیزی عمومی).
