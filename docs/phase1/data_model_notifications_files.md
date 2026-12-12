## ۱۱. اعلان‌ها و فایل‌ها

**`notifications`**: `person_id`، `kind`، `level` (`urgent`, `important`, `normal`, `info`)، `title` (بدون محتوای حساس)، `ref_type`، `ref_id`، `read_at`، `push_sent_at`.
**`notification_prefs`**: `person_id`، `kind`، `muted`، `quiet_outside_shift`.
**`sms_log`**: `person_id`، `kind` (`login`, `otp`, `urgent`, `letter`)، `provider_ref`، `status`، `sent_at`، `cost_units`.

**`files`**: `owner_id`، `kind` (`photo`, `video`, `voice`, `doc`, `signature`, `logo`, `pdf_source`)، `mime`، `size_bytes`، `duration_sec`، `storage_path`، `scanned_at`، `scan_status`، `expires_at` (طبق سیاست نگهداری).
