## ۱۰. شیفت و پیگیری (درخواست‌های ۲۵ و ۲۶)

**`handovers`**: `unit_id`، `shift_id`، `shift_date`، `from_person_id`، `status` (`open`, `submitted`, `late`, `confirmed`)، `due_at`، `submitted_at`، `supervisor_confirmed_by`، `supervisor_confirmed_at`، `note`.
**`handover_items`**: `handover_id`، `task_id` (null)، `text`، `voice_file_id`، `source` (`auto`, `manual`).
**`handover_receipts`**: `handover_id`، `to_person_id`، `due_at`، `read_at`.

**`delay_records`** (ثبت تأخیر)

| فیلد | نوع | توضیح |
| --- | --- | --- |
| person_id | fk | کسی که تأخیر به نام اوست |
| kind | enum | `handover_late`, `read_late`, `task_late`, `approval_late`, `ack_late` |
| ref_type, ref_id | | مرجع |
| due_at, actual_at | | |
| status | enum | `open`, `excused`, `resolved` |
| excused_by, reason | | سرپرستِ ثبت‌کننده «با دلیل» |
| notified_person_at | | زمان اعلان به خود فرد |

**`escalation_rules`**: `kind`، `offset_minutes` (نسبت به موعد)، `target` (`self`, `supervisor`, `next_superior`, `head`)، `repeat_minutes`، `active`.
**`escalation_log`**: `rule_id`، `ref_type`، `ref_id`، `target_person_id`، `fired_at`، `acknowledged_at`.
