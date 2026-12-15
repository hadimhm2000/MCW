"""Catalogue of every business setting: type, default, group and Persian description.

Values are stored in the `settings` table; this file only declares what may be stored.
Nothing here is factory-specific: defaults are generic and every value is editable in the UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

SettingType = Literal["int", "bool", "str", "choice", "list", "dict"]


@dataclass(frozen=True)
class SettingDef:
    key: str
    type: SettingType
    default: Any
    group: str
    label: str
    description: str = ""
    choices: tuple[str, ...] = ()
    min_value: int | None = None
    max_value: int | None = None
    item_choices: tuple[str, ...] = field(default=())


GROUPS: dict[str, str] = {
    "factory": "کارخانه",
    "calendar": "تقویم",
    "login": "ورود و امنیت",
    "sms": "پیامک",
    "files": "فایل و رسانه",
    "retention": "نگهداری داده",
    "people": "افراد",
    "org": "ساختار سازمانی",
    "work": "کار و شیفت",
    "messenger": "پیام‌رسان و اعلان",
    "forms": "فرم و امضا",
    "backup": "پشتیبان و پایش",
}

DEFINITIONS: tuple[SettingDef, ...] = (
    # factory
    SettingDef("factory.name", "str", "", "factory", "نام کارخانه"),
    SettingDef(
        "factory.logo_file_id",
        "int",
        0,
        "factory",
        "لوگو",
        "شناسه فایل لوگو (از صفحه تنظیمات بارگذاری می‌شود).",
    ),
    SettingDef("factory.time_zone", "str", "Asia/Tehran", "factory", "منطقه زمانی"),
    # calendar
    SettingDef("calendar.kind", "choice", "jalali", "calendar", "تقویم", choices=("jalali", "gregorian")),
    SettingDef(
        "calendar.weekend_days",
        "list",
        ["fri"],
        "calendar",
        "روزهای تعطیل هفته",
        item_choices=("sat", "sun", "mon", "tue", "wed", "thu", "fri"),
    ),
    # login
    SettingDef(
        "login.max_failed", "int", 5, "login", "تعداد تلاش ناموفق تا قفل موقت", min_value=3, max_value=20
    ),
    SettingDef("login.lock_minutes", "int", 15, "login", "مدت قفل موقت (دقیقه)", min_value=1, max_value=1440),
    SettingDef(
        "login.rate_per_minute",
        "int",
        10,
        "login",
        "سقف تلاش ورود در دقیقه برای هر IP",
        min_value=3,
        max_value=600,
    ),
    SettingDef(
        "session.idle_minutes",
        "int",
        480,
        "login",
        "خروج خودکار پس از بیکاری (دقیقه)",
        min_value=5,
        max_value=10080,
    ),
    SettingDef(
        "session.remember_days", "int", 30, "login", "به‌یادسپردن دستگاه (روز)", min_value=0, max_value=90
    ),
    SettingDef(
        "kiosk.idle_seconds", "int", 120, "login", "خروج خودکار کیوسک (ثانیه)", min_value=15, max_value=3600
    ),
    SettingDef(
        "mfa.required_templates",
        "list",
        ["admin", "upstream"],
        "login",
        "قالب‌هایی که مرحله دوم برایشان اجباری است",
        "کد قالب‌ها. پست با سطح مدیرعامل همیشه اجباری است.",
    ),
    SettingDef(
        "mfa.required_permissions",
        "list",
        ["print.official", "sign.approver"],
        "login",
        "اجازه‌هایی که مرحله دوم را اجباری می‌کنند",
    ),
    SettingDef("invite.ttl_hours", "int", 24, "login", "اعتبار لینک دعوت (ساعت)", min_value=1, max_value=24),
    SettingDef(
        "account.password_min_length",
        "int",
        8,
        "login",
        "کمترین طول رمز عبور",
        "رمز عبور می‌تواند حروف انگلیسی، عدد و نماد داشته باشد.",
        min_value=6,
        max_value=32,
    ),
    SettingDef(
        "account.activation_sms",
        "bool",
        False,
        "login",
        "تأیید شماره موبایل با پیامک هنگام فعال‌سازی حساب",
        "وقتی درگاه پیامک وصل شد روشن کنید؛ خاموش: شماره واردشده بدون پیامک ذخیره می‌شود.",
    ),
    # sms
    SettingDef(
        "sms.login_mode",
        "choice",
        "all",
        "sms",
        "پیامک ورود",
        "all: هر نشست تازه؛ new_device: فقط دستگاه جدید",
        choices=("all", "new_device", "off"),
    ),
    SettingDef(
        "sms.otp_ttl_seconds", "int", 120, "sms", "اعتبار کد پیامکی (ثانیه)", min_value=60, max_value=600
    ),
    SettingDef("sms.otp_max_attempts", "int", 5, "sms", "حداکثر تلاش کد پیامکی", min_value=1, max_value=10),
    # files
    SettingDef(
        "media.limits",
        "dict",
        {
            "photo": {"max_mb": 10},
            "video": {"max_mb": 25, "max_seconds": 30},
            "voice": {"max_mb": 5, "max_seconds": 180},
            "doc": {"max_mb": 10},
            "signature": {"max_mb": 1},
            "logo": {"max_mb": 2},
            "pdf_source": {"max_mb": 10},
        },
        "files",
        "سقف حجم رسانه",
    ),
    SettingDef(
        "media.storage_cap_gb",
        "int",
        50,
        "files",
        "سقف فضای ذخیره رسانه (گیگابایت)",
        min_value=1,
        max_value=100000,
    ),
    SettingDef(
        "files.image_max_px",
        "int",
        1600,
        "files",
        "بیشترین طول ضلع عکس پس از فشرده‌سازی",
        min_value=320,
        max_value=8000,
    ),
    SettingDef("files.image_quality", "int", 80, "files", "کیفیت فشرده‌سازی عکس", min_value=30, max_value=95),
    SettingDef(
        "files.signed_url_seconds",
        "int",
        300,
        "files",
        "اعتبار لینک موقت دانلود (ثانیه)",
        min_value=30,
        max_value=3600,
    ),
    # retention
    SettingDef(
        "retention.media_days",
        "dict",
        {"video": 90, "voice": 90, "photo": 365, "doc": 365},
        "retention",
        "نگهداری رسانه (روز)",
    ),
    SettingDef("retention.login_days", "int", 730, "retention", "نگهداری رویدادهای ورود (روز)", min_value=30),
    # org
    SettingDef(
        "org.new_badge_days",
        "int",
        7,
        "org",
        "تا چند روز پست تازه نشان «جدید» دارد",
        min_value=0,
        max_value=90,
    ),
    # people
    SettingDef(
        "people.phone_visibility_default",
        "choice",
        "all",
        "people",
        "نمایش پیش‌فرض شماره تماس",
        choices=("all", "chain"),
    ),
    SettingDef(
        "bulk.undo_hours",
        "int",
        72,
        "people",
        "مهلت بازگردانی عملیات گروهی (ساعت)",
        min_value=1,
        max_value=720,
    ),
    SettingDef(
        "hr.sync_hour", "int", 3, "people", "ساعت همگام‌سازی روزانه منابع انسانی", min_value=0, max_value=23
    ),
    # work (used in later phases; listed so the admin sees them from day one)
    SettingDef(
        "task.default_due_hours",
        "dict",
        {"urgent": 1, "important": 8, "normal": 24},
        "work",
        "موعد پیش‌فرض کار (ساعت)",
    ),
    SettingDef("reassign.max", "int", 3, "work", "حداکثر واگذاری مجدد", min_value=1, max_value=10),
    SettingDef(
        "colleague.other_side_approval",
        "bool",
        False,
        "work",
        "افزودن همکار: تأیید سرپرست طرف مقابل هم لازم است",
        "خاموش: تأیید سرپرست درخواست‌دهنده کافی است و همکار فوراً اضافه می‌شود. روشن: سرپرست هر دو طرف باید تأیید کنند.",
    ),
    SettingDef(
        "shift.reminders",
        "dict",
        {
            "before_end_minutes": 30,
            "read_deadline_minutes": 15,
            "late_after_minutes": 15,
            "read_late_after_minutes": 15,
            "head_after_minutes": 30,
        },
        "work",
        "یادآوری‌های تحویل شیفت",
        "یادآوری پیش از پایان شیفت، مهلت «خوانده شد» پس از شروع شیفت، و فاصله ثبت تأخیر و هشدار به بالادست (دقیقه).",
    ),
    SettingDef(
        "escalation.task",
        "dict",
        {
            "remind_unseen_minutes": 30,
            "supervisor_unseen_minutes": 120,
            "supervisor_unseen_urgent_minutes": 30,
            "next_superior_after_due_minutes": 120,
        },
        "work",
        "پیگیری کارها (دقیقه)",
        "یادآوری کار دیده‌نشده، هشدار به سرپرست (عادی و فوری) و هشدار به بالادست بعدی پس از گذشتن موعد.",
    ),
    SettingDef(
        "escalation.approval",
        "dict",
        {"remind_minutes": 30, "next_superior_minutes": 120},
        "work",
        "پیگیری تأیید درخواست‌ها (دقیقه)",
    ),
    SettingDef(
        "escalation.letter",
        "dict",
        {"remind_before_minutes": 240, "supervisor_after_minutes": 60},
        "work",
        "پیگیری مهلت پاسخ نامه (دقیقه)",
        "یادآوری به گیرنده پیش از پایان مهلت و هشدار به سرپرست او پس از گذشتن مهلت.",
    ),
    SettingDef(
        "announce.reminder_hours",
        "int",
        24,
        "messenger",
        "فاصله یادآوری اعلان خوانده‌نشده (ساعت)",
        min_value=1,
        max_value=720,
    ),
    SettingDef(
        "announce.reminder_max",
        "int",
        3,
        "messenger",
        "بیشترین تعداد یادآوری اعلان",
        min_value=0,
        max_value=20,
    ),
    SettingDef(
        "escalation.duty",
        "dict",
        {"remind_minutes": 1440, "supervisor_minutes": 1440},
        "work",
        "پیگیری «دیدم» وظایف (دقیقه)",
        "یادآوری به فرد و گزارش به سرپرست وقتی وظیفه تازه یا تغییرکرده «دیدم» نخورده است.",
    ),
    SettingDef(
        "reassign.supervisor_change_minutes",
        "int",
        60,
        "work",
        "مهلت سرپرست برای تغییر واگذاری مستقیم (دقیقه)",
        min_value=0,
        max_value=1440,
    ),
    SettingDef("home.max_buttons", "int", 6, "work", "حداکثر دکمه بزرگ صفحه اصلی", min_value=1, max_value=6),
    SettingDef(
        "notify.quiet_outside_shift",
        "bool",
        True,
        "work",
        "بی‌صدا بیرون از شیفت (به‌جز فوری)",
    ),
    SettingDef(
        "forms.import_timeout_seconds",
        "int",
        60,
        "forms",
        "حداکثر زمان پردازش PDF یا عکس فرم (ثانیه)",
        min_value=10,
        max_value=600,
    ),
    SettingDef(
        "forms.import_memory_mb",
        "int",
        1024,
        "forms",
        "حداکثر حافظه پردازش PDF یا عکس فرم (مگابایت)",
        min_value=256,
        max_value=4096,
    ),
    SettingDef(
        "forms.signature_min_ink_px",
        "int",
        150,
        "forms",
        "کمترین مقدار جوهر امضا (پیکسل)",
        "امضای خالی یا خیلی کوتاه پذیرفته نمی‌شود.",
        min_value=10,
        max_value=10000,
    ),
    SettingDef(
        "forms.signature_min_width_pct",
        "int",
        15,
        "forms",
        "کمترین پهنای امضا (درصد کادر)",
        min_value=1,
        max_value=90,
    ),
    SettingDef(
        "backup.keep_copies",
        "int",
        30,
        "backup",
        "تعداد نسخه‌های پشتیبان نگهداری‌شده",
        "پشتیبان رمزنگاری‌شده هر شب گرفته می‌شود و قدیمی‌ترها پاک می‌شوند.",
        min_value=3,
        max_value=365,
    ),
    SettingDef(
        "backup.max_age_hours",
        "int",
        26,
        "backup",
        "هشدار اگر آخرین پشتیبان قدیمی‌تر از این باشد (ساعت)",
        min_value=2,
        max_value=240,
    ),
    SettingDef(
        "security.write_rate_per_minute",
        "int",
        120,
        "login",
        "سقف درخواست‌های ثبت و تغییر در دقیقه برای هر نفر",
        "بیش از این، سامانه چند لحظه صبر می‌خواهد (جلوگیری از سوءاستفاده).",
        min_value=10,
        max_value=10000,
    ),
)

BY_KEY: dict[str, SettingDef] = {d.key: d for d in DEFINITIONS}
