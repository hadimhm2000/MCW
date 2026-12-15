"""The home-page menu, grouped, with related pages merged into one button.

A merged button opens its first page the person may use; that page (and every other page of the
group) shows the group's tabs on top (template tag `section_tabs`). Admin pages sit behind one
«مدیریت سامانه» button whose page lists them in groups.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.urls import NoReverseMatch, reverse

from org.access import can

# Tabs of one merged button: (permission or None, url name, tab label).
Tab = tuple[str | None, str, str]

SECTIONS: dict[str, tuple[Tab, ...]] = {
    "duties": ((None, "my_duties", "وظایف من"), ("duty.assign", "team_duties", "وظایف زیرمجموعه")),
    "people": ((None, "colleagues", "همکاران من"), ("people.view", "people_search", "جستجوی همکاران")),
    "alerts": ((None, "notifications", "اعلان‌های من"), (None, "announcements", "اعلان عمومی")),
    "reports": (
        (None, "reports_index", "گزارش‌ها"),
        (None, "my_history", "سابقه من"),
        (None, "my_delays", "سابقه تأخیرهای من"),
    ),
    "handover": (
        ("shift.handover", "my_handover", "تحویل شیفت من"),
        ("shift.handover", "handover_received", "تحویل دریافتی"),
        ("shift.handover.approve", "handover_review", "بازبینی"),
    ),
    "me": ((None, "profile_me", "پروفایل من"), (None, "security_settings", "تنظیمات امنیتی")),
}

# Home groups: (heading, [(section key or url name, icon, label)]). A section key opens its first allowed tab.
HOME_GROUPS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    (
        "کار من",
        (
            ("section:duties", "tasks", "وظایف"),
            ("todo_list", "check", "کارهای من (یادداشت شخصی)"),
            ("collab_list", "users", "کار مشترک"),
            ("section:handover", "repeat", "تحویل شیفت"),
        ),
    ),
    (
        "ارتباطات",
        (
            ("chat_home", "chat", "پیام‌ها"),
            ("section:alerts", "bell", "اعلان‌ها"),
            ("letters_inbox", "mail", "نامه‌ها"),
            ("section:people", "users", "همکاران"),
        ),
    ),
    (
        "فرم و گزارش",
        (
            ("my_forms", "file-text", "فرم‌ها"),
            ("section:reports", "chart", "گزارش‌ها و سابقه"),
        ),
    ),
    (
        "سازمان و حساب من",
        (
            ("org_tree", "tree", "درخت سازمانی"),
            ("section:me", "user", "پروفایل و امنیت"),
            ("admin_hub", "settings", "مدیریت سامانه"),
        ),
    ),
)
SINGLE_PERMS = {"chat_home": "message.send", "org_tree": "org.view"}

# Admin page: (heading, [(permission, url name, icon, label)]).
ADMIN_GROUPS: tuple[tuple[str, tuple[tuple[str, str, str, str], ...]], ...] = (
    (
        "کارخانه",
        (
            ("settings.manage", "factory_settings", "settings", "تنظیمات کارخانه"),
            ("settings.manage", "shift_admin", "calendar", "شیفت‌ها"),
            ("settings.manage", "request_types", "file-text", "انواع درخواست"),
            ("org.edit", "home_buttons", "home", "دکمه‌های صفحه اصلی"),
        ),
    ),
    (
        "فرم و نامه",
        (
            ("forms.build", "form_admin_list", "file-text", "کتابخانه فرم"),
            ("letterhead.manage", "letterhead_list", "file-text", "سربرگ‌ها"),
        ),
    ),
    (
        "افراد",
        (
            ("people.import", "people_import", "upload", "ورود افراد"),
            ("people.manage", "activation_links", "users", "لینک‌های فعال‌سازی"),
            ("bulk.assign", "bulk_assign", "tasks", "تخصیص گروهی"),
        ),
    ),
)


@dataclass
class Link:
    href: str
    icon: str
    label: str


def _url(name: str) -> str | None:
    try:
        return reverse(name)
    except NoReverseMatch:
        return None


def section_tabs(person: Any, key: str) -> list[tuple[str, str]]:
    """(href, label) of the tabs of one merged button that this person may open."""
    out = []
    for perm, name, label in SECTIONS.get(key, ()):
        href = _url(name)
        if href and (perm is None or can(person, perm)):
            out.append((href, label))
    return out


def admin_links(person: Any) -> list[tuple[str, list[Link]]]:
    groups = []
    for heading, rows in ADMIN_GROUPS:
        links = [
            Link(href, icon, label)
            for perm, name, icon, label in rows
            if can(person, perm) and (href := _url(name))
        ]
        if links:
            groups.append((heading, links))
    return groups


def home_groups(person: Any) -> list[tuple[str, list[Link]]]:
    groups = []
    for heading, rows in HOME_GROUPS:
        links = []
        for target, icon, label in rows:
            if target.startswith("section:"):
                tabs = section_tabs(person, target.removeprefix("section:"))
                href = tabs[0][0] if tabs else None
            elif target == "admin_hub":
                href = _url(target) if admin_links(person) else None
            else:
                perm = SINGLE_PERMS.get(target)
                href = _url(target) if perm is None or can(person, perm) else None
            if href:
                links.append(Link(href, icon, label))
        if links:
            groups.append((heading, links))
    return groups


def preview_labels(perms: set[str]) -> list[str]:
    """Labels of the home buttons a permission template would show (role editor preview)."""
    labels = []
    for _heading, rows in HOME_GROUPS:
        for target, _icon, label in rows:
            if target.startswith("section:"):
                tabs = SECTIONS[target.removeprefix("section:")]
                ok = any(p is None or p in perms for p, _n, _l in tabs)
            elif target == "admin_hub":
                ok = any(p in perms for _h, rows2 in ADMIN_GROUPS for p, *_ in rows2)
            else:
                p = SINGLE_PERMS.get(target)
                ok = p is None or p in perms
            if ok:
                labels.append(label)
    return labels
