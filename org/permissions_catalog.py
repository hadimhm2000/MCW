"""System data: permission codes and the 8 system templates (section 15 of the map).

This is NOT factory data. Which template a post uses is factory data (starter packs / UI).
"""

from __future__ import annotations

# key, Persian title, sensitive (only the admin may grant it)
PERMISSIONS: tuple[tuple[str, str, bool], ...] = (
    ("request.create", "ثبت درخواست", False),
    ("task.own", "دیدن و پاسخ به کارهای خود", False),
    ("shift.handover", "تحویل شیفت", False),
    ("message.send", "پیام", False),
    ("form.fill", "پر کردن فرم‌های مجاز", False),
    ("collab.create", "ساخت کار مشترک", False),
    ("colleague.suggest", "پیشنهاد همکار", False),
    ("request.approve", "تأیید و رد درخواست", False),
    ("request.refer", "ارجاع درخواست", False),
    ("colleague.approve", "تأیید همکار و کار مشترک", False),
    ("duty.assign", "تعیین وظایف زیرمجموعه", False),
    ("channel.create", "ساخت کانال", False),
    ("shift.handover.approve", "تأیید تحویل شیفت", False),
    ("print.official", "چاپ رسمی", False),
    ("letter.send", "ارسال نامه", False),
    ("report.unit", "دیدن گزارش واحد", False),
    ("approval.senior", "تأییدیه‌های ارشد", False),
    ("report.management", "گزارش مدیریتی", False),
    ("space.create", "ساخت فضای چت", False),
    ("announce.management", "اعلان به مدیریت خود", False),
    ("letter.number", "شماره‌دهی نامه", False),
    ("letter.archive", "بایگانی نامه", False),
    ("report.summary", "خلاصه و گزارش کل", False),
    ("sign.approver", "امضای تأییدکننده", False),
    ("org.view", "دیدن درخت سازمانی", False),
    ("people.view", "دیدن پروفایل همکاران", False),
    ("org.edit", "ساخت و ویرایش پست و واحد", False),
    ("bulk.assign", "تخصیص گروهی بالادست", True),
    ("announce.public.post", "ارسال در کانال عمومی", True),
    ("announce.grant", "دادن اجازه ارسال اعلان", True),
    ("people.manage", "مدیریت کاربران", True),
    ("people.import", "واردکردن افراد از منبع بیرونی", True),
    ("templates.manage", "ساخت و ویرایش قالب‌های دسترسی", True),
    ("forms.build", "ورود یا ویرایش فرم‌ساز", True),
    ("letterhead.manage", "مدیریت سربرگ", True),
    ("settings.manage", "تنظیمات کارخانه", True),
    ("audit.view", "دیدن گزارش ممیزی", True),
    ("backup.manage", "ممیزی و پشتیبان", True),
    ("memo.view_person", "دیدن سابقه افراد", True),
)

_BASE = ("org.view", "people.view")
# 2026-12-15 owner: every person may start a shared task (map 8.2 step 1); supervisors still approve.
_EXECUTIVE = (
    *_BASE,
    "request.create",
    "task.own",
    "shift.handover",
    "message.send",
    "form.fill",
    "collab.create",
)
_EXPERT = (*_EXECUTIVE, "colleague.suggest")
_SUPERVISOR = (
    *_EXPERT,
    "request.approve",
    "request.refer",
    "colleague.approve",
    "duty.assign",
    "channel.create",
    "shift.handover.approve",
    "report.unit",  # owner's decision 2026-12-13: supervisors see unit reports by default (in their scope)
)
_HEAD = (*_SUPERVISOR, "print.official", "letter.send")
_MANAGER = (*_HEAD, "approval.senior", "report.management", "space.create", "announce.management")
_SECRETARIAT = (*_EXECUTIVE, "letter.number", "letter.send", "letter.archive", "print.official")
_UPSTREAM = (*_BASE, "report.summary", "report.management", "report.unit", "message.send")
_ADMIN = (
    *_BASE,
    "message.send",
    "request.create",
    "org.edit",
    "bulk.assign",
    "announce.public.post",
    "announce.grant",
    "people.manage",
    "people.import",
    "templates.manage",
    "forms.build",
    "letterhead.manage",
    "settings.manage",
    "audit.view",
    "backup.manage",
)

# code -> (Persian name, base scope, permissions)
TEMPLATES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "executive": ("اجرایی", "self", _EXECUTIVE),
    "expert": ("کارشناس", "self", _EXPERT),
    "supervisor": ("سرپرست", "shift", _SUPERVISOR),
    "head": ("رئیس", "branch", _HEAD),
    "manager": ("مدیر", "management", _MANAGER),
    "secretariat": ("دبیرخانه", "self", _SECRETARIAT),
    "upstream": ("بالادستی", "all", _UPSTREAM),
    "admin": ("ادمین", "all", _ADMIN),
}

# Extra permissions of the CEO post ("بالادستی +", section 15). Used by the setup wizard
# to build a CEO template from the upstream template; the admin may change it later.
CEO_EXTRA: tuple[str, ...] = ("announce.public.post", "announce.grant", "org.edit")
