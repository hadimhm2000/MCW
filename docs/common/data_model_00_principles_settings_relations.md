## ۱. اصول

- **کلید یکتای فرد:** `employee_code` (شناسه پرسنلی). نام کاربری هم همین است.
- **حذف فیزیکی نداریم.** پست، فرد، فرم و واحد `status = inactive` می‌شوند.
- **رکورد ثبت‌شده ویرایش نمی‌شود:** رویداد (`activity_events`)، امضا و نسخه فرم فقط افزودنی‌اند.
- **دامنه دید در خود پایگاه داده** اعمال می‌شود (Row-Level Security) نه فقط در صفحه.
- **تاریخ و ساعت** در پایگاه به UTC ذخیره و به تقویم شمسی و ساعت ایران نمایش داده می‌شود.
- **جدول مسیر درخت (`position_paths`)** برای پیداکردن سریع «همه بالادست‌ها» و «همه زیرمجموعه‌ها» نگهداری می‌شود.


## ۱۳. تنظیمات

**`settings`**: `key`، `value` (jsonb). نمونه کلیدها: `media.limits`، `retention.media_days`، `sms.login_mode`، `mfa.required_templates`، `shift.reminders`، `task.default_due_hours`، `reassign.max`، `invite.ttl_hours`.


## ۱۴. رابطه‌های اصلی (نمودار متنی)

```
units 1─* positions *─* persons (via person_positions)
positions *─1 permission_templates
positions 1─* position_duties
persons 1─1 credentials, mfa_settings; 1─* sessions
request_types 1─* requests 1─* tasks *─1 persons (assigned_to)
collab_projects 1─* collab_members, collab_items, tasks
spaces 1─* channels 1─* messages; channels *─* persons (channel_members)
forms 1─* form_versions 1─* submissions 1─* submission_steps
signatures → submissions | letters | submission_steps
handovers 1─* handover_items, handover_receipts
persons 1─* delay_records
همه جدول‌ها ─→ activity_events (رویداد)
```


## ۱۵. قواعد جامعیت مهم

1. بالادست یک پست نمی‌تواند خود پست یا زیرمجموعه‌اش باشد (قید و آزمون در `position_paths`).
2. پست دارای فرد فعال حذف نمی‌شود؛ فقط غیرفعال یا جابه‌جا می‌شود.
3. `invite_links.used_at` یک‌بار نوشته می‌شود (به‌روزرسانی شرطی `WHERE used_at IS NULL AND expires_at > now()`).
4. `submissions` پس از `locked = true` فقط از طریق `submission_steps` تغییر وضعیت می‌دهد.
5. `tasks.reassign_count` از ۳ بالاتر نمی‌رود؛ در ۳، `assigned_to` به سرپرست برمی‌گردد.
6. `announcement_posters` فقط توسط دارندگان `announce.grant` (مدیرعامل و ادمین) نوشته می‌شود و گیرنده نمی‌تواند آن را به دیگری بدهد.
7. `client_uuid` روی پیام، فرم و درخواست یکتاست تا ارسال دوباره آفلاین تکراری نسازد.
8. هر نوشتن در جدول‌های حساس یک `activity_events` هم‌تراکنش می‌سازد.
