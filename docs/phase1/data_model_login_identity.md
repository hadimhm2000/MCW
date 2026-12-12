## ۴. ورود و هویت (درخواست‌های ۷، ۸، ۲۴)

**`credentials`**: `person_id`، `pin_hash`، `failed_count`، `locked_until`، `pin_changed_at`.

**`mfa_settings`**: `person_id`، `method` (`none`, `sms`, `totp`)، `totp_secret_enc`، `enabled_at`.
**`mfa_recovery_codes`**: `person_id`، `code_hash`، `used_at`.
**`mfa_challenges`**: `person_id`، `kind`، `code_hash`، `expires_at`، `attempts`، `consumed_at`.

**`sessions`**: `person_id`، `device_label`، `user_agent`، `ip`، `started_at`، `last_seen_at`، `ended_at`، `trusted_until` (به‌یادسپردن ۳۰ روزه)، `is_kiosk`.

**`login_notices`**: `session_id`، `sms_log_id`، `denied_at` (لینک «من نبودم»)، `locked_account` (bool).

**`invite_links`**

| فیلد | نوع | توضیح |
| --- | --- | --- |
| token_hash | text unique | فقط هش ذخیره می‌شود |
| purpose | enum | `add_colleague`, `join_channel`, `join_collab`, `activate_account`, `register_kiosk` |
| target_type, target_id | | هدف مشخص |
| created_by | fk persons | |
| expires_at | timestamptz | ساخت + ۲۴ ساعت |
| used_at, used_by | | یک‌بار مصرف |
| revoked_at | | ابطال |
| needs_approval | bool | |
