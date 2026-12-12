## ۷. پیام‌رسان و اعلان عمومی (درخواست‌های ۱۱ تا ۱۳)

**`spaces`**: `owner_id`، `name`، `unit_id`، `status`.
**`channels`**: `space_id`، `name`، `kind` (`text`, `announce_only`, `collab`, `public`)، `archived_at`.
**`channel_members`**: `channel_id`، `person_id`، `role` (`owner`, `admin`, `member`, `read_only`)، `muted_until`، `last_read_message_id`.

**`conversations`** (مستقیم و گروهی کوچک): `kind` (`dm`, `group`)؛ **`conversation_members`**.

**`messages`**

| فیلد | نوع | توضیح |
| --- | --- | --- |
| channel_id یا conversation_id | fk | یکی از دو |
| sender_id | fk persons | |
| parent_id | fk messages, null | رشته‌پیام |
| body | text | |
| kind | enum | `text`, `voice`, `video`, `image`, `file`, `system` |
| edited_at, deleted_at | | حذف نرم؛ نسخه قبلی نگه داشته می‌شود |
| client_uuid | uuid unique | برای جلوگیری از تکرار در حالت آفلاین |

**`message_files`**، **`message_reactions`** (`message_id`, `person_id`, `emoji`)، **`message_pins`**، **`mentions`**.

**اعلان عمومی**

**`announcements`**: `author_id`، `title`، `body`، `level` (`normal`, `important`, `urgent`)، `requires_read_ack`، `target` (jsonb: همه یا واحدها)، `allow_comments`، `published_at`.
**`announcement_reads`**: `announcement_id`، `person_id`، `read_at`.
**`announcement_posters`** (اجازه ارسال): `person_id`، `granted_by` (فقط مدیرعامل یا ادمین)، `from_at`، `to_at`، `revoked_at`، `reason`.
