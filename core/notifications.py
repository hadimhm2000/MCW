"""In-app notifications. The title comes ONLY from this catalogue: a notification never carries
free text, so it can never leak message/letter content or personal data (section 13).

Delivery (Web Push, SMS for urgent events, quiet hours) is added by `core.delivery` (step 2.6);
`notify` schedules it after the transaction commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import connection, transaction
from django.db.models import Q

from core.models import Notification, NotificationLevel

if TYPE_CHECKING:
    from identity.models import Person


@dataclass(frozen=True)
class Kind:
    title: str
    level: str = NotificationLevel.IMPORTANT
    url: str = "/notifications/"  # may contain {ref_id}


KINDS: dict[str, Kind] = {
    # security (section 13 of phase 1)
    "login.denied": Kind(
        "حساب یک همکار به‌دلیل ورود ناشناس قفل شد", NotificationLevel.URGENT, "/people/{ref_id}/"
    ),
    # system watch (step 3.12): fixed titles, no details
    "system.audit_broken": Kind(
        "هشدار ممیزی: زنجیره ثبت اقدام‌ها ناسازگار است", NotificationLevel.URGENT, "/"
    ),
    "system.backup_failed": Kind("پشتیبان‌گیری یا آزمون بازیابی ناموفق بود", NotificationLevel.URGENT, "/"),
    "system.health": Kind("یک بخش از سرور مشکل دارد", NotificationLevel.IMPORTANT, "/"),
    # requests and approvals (section 7.1)
    "request.pending_approval": Kind("درخواست تازه‌ای منتظر تأیید شماست", url="/requests/{ref_id}/"),
    "request.urgent_pending": Kind(
        "درخواست فوری منتظر تأیید شماست", NotificationLevel.URGENT, "/requests/{ref_id}/"
    ),
    "request.approved": Kind("درخواست شما تأیید شد", NotificationLevel.NORMAL, "/requests/{ref_id}/"),
    "request.rejected": Kind("درخواست شما رد شد", url="/requests/{ref_id}/"),
    "request.assigned": Kind("درخواست شما ارجاع شد", NotificationLevel.NORMAL, "/requests/{ref_id}/"),
    "request.seen": Kind("درخواست شما دیده شد", NotificationLevel.NORMAL, "/requests/{ref_id}/"),
    "request.done": Kind("درخواست شما انجام شد؛ لطفاً تأیید کنید", url="/requests/{ref_id}/"),
    "request.returned": Kind("درخواست شما برای پیگیری برگردانده شد", url="/requests/{ref_id}/"),
    "request.closed": Kind("درخواست بسته شد", NotificationLevel.NORMAL, "/requests/{ref_id}/"),
    "request.reopened": Kind("درخواست‌دهنده کار را برگرداند", url="/requests/{ref_id}/"),
    "request.incident": Kind("گزارش حادثه یا خطر ثبت شد", NotificationLevel.URGENT, "/requests/{ref_id}/"),
    # tasks (sections 7.2, 7.3)
    # 2026-12-15 owner: a new task opens «کارهای واگذارشده به من» on the «کارها» page, at that task
    "task.assigned": Kind("کار تازه‌ای به شما ارجاع شد", url="/dashboard/#task-{ref_id}"),
    "task.urgent_assigned": Kind(
        "کار فوری به شما ارجاع شد", NotificationLevel.URGENT, "/dashboard/#task-{ref_id}"
    ),
    "task.seen": Kind("کار ارجاعی شما دیده شد", NotificationLevel.NORMAL, "/tasks/{ref_id}/"),
    "task.declined": Kind("گیرنده کار را نمی‌تواند انجام دهد", url="/tasks/{ref_id}/"),
    "task.reassigned": Kind("یک کار به نفر دیگری واگذار شد", url="/tasks/{ref_id}/"),
    "task.returned": Kind("یک کار برای ارجاع دوباره به شما برگشت", url="/tasks/{ref_id}/"),
    "task.done": Kind("کار ارجاعی انجام شد", NotificationLevel.NORMAL, "/tasks/{ref_id}/"),
    # follow-up and delays (sections 7.4, 12.3)
    "followup.reminder": Kind("یادآوری: کاری منتظر شماست", url="/notifications/"),
    "followup.supervisor": Kind("هشدار پیگیری: کاری در واحد شما معطل مانده است", url="/notifications/"),
    "followup.escalated": Kind("هشدار پیگیری: موردی از زیرمجموعه شما معطل مانده است", url="/notifications/"),
    "delay.recorded": Kind("یک تأخیر به نام شما ثبت شد", url="/delays/"),
    "delay.excused": Kind("تأخیر شما «با دلیل» ثبت شد", NotificationLevel.NORMAL, "/delays/"),
    # shift handover (section 12.1)
    "handover.reminder": Kind("یادآوری: تحویل شیفت را ثبت کنید", url="/handover/"),
    "handover.submitted": Kind("تحویل شیفت ثبت شد", NotificationLevel.IMPORTANT, "/handover/received/"),
    "handover.read_required": Kind("خواندن تحویل شیفت لازم است", url="/handover/received/"),
    "handover.read": Kind("تحویل شیفت خوانده شد", NotificationLevel.NORMAL, "/handover/{ref_id}/"),
    "handover.missing": Kind("هشدار: تحویل شیفت ثبت نشده است", url="/handover/review/"),
    "handover.unread": Kind("هشدار: تحویل شیفت خوانده نشده است", url="/handover/review/"),
    "handover.confirmed": Kind(
        "سرپرست تحویل شیفت را تأیید کرد", NotificationLevel.NORMAL, "/handover/{ref_id}/"
    ),
    # duties and colleagues (sections 8.1, 8.3)
    "duty.changed": Kind("وظیفه تازه یا تغییرکرده دارید؛ لطفاً «دریافت شد» را بزنید", url="/duties/"),
    "duty.done": Kind("یک وظیفه زیرمجموعه انجام شد", NotificationLevel.NORMAL, "/duties/team/"),
    "duty.unacknowledged": Kind("وظیفه‌ای در زیرمجموعه شما هنوز دیده نشده است", url="/duties/team/"),
    "colleague.request": Kind("درخواست تازه همکار منتظر تأیید شماست", url="/colleagues/approvals/"),
    "colleague.approved": Kind("همکار تازه به فهرست شما اضافه شد", NotificationLevel.NORMAL, "/colleagues/"),
    "colleague.rejected": Kind("درخواست همکار رد شد", NotificationLevel.NORMAL, "/colleagues/"),
    # forms (section 11.4): never the content, only that a form arrived or moved
    "form.received": Kind("فرم جدید دارید", url="/forms/s/{ref_id}/"),
    "form.seen": Kind("فرم شما دیده شد", NotificationLevel.NORMAL, "/forms/s/{ref_id}/"),
    "form.next_step": Kind("فرم شما به مرحله بعد رفت", NotificationLevel.NORMAL, "/forms/s/{ref_id}/"),
    "form.approved": Kind("فرم شما تأیید شد", NotificationLevel.NORMAL, "/forms/s/{ref_id}/"),
    "form.rejected": Kind("فرم شما رد شد", url="/forms/s/{ref_id}/"),
    # letters (section 10): never the subject or the text
    "report.ready": Kind(
        "گزارش زمان‌بندی‌شده شما آماده است", NotificationLevel.INFO, "/reports/schedules/{ref_id}/open/"
    ),
    "letter.new": Kind("نامه تازه دارید", url="/letters/{ref_id}/"),
    "letter.referred": Kind("نامه‌ای به شما ارجاع شد", url="/letters/{ref_id}/"),
    "letter.replied": Kind("به نامه شما پاسخ داده شد", NotificationLevel.NORMAL, "/letters/{ref_id}/"),
    # messenger (section 9.1): never the text, only that something arrived
    # shared multi-person task (section 8.2)
    "collab.approval_needed": Kind("عضویت در یک کار مشترک منتظر تأیید شماست", url="/collab/approvals/"),
    "collab.approved": Kind("عضویت شما در کار مشترک تأیید شد", NotificationLevel.NORMAL, "/collab/{ref_id}/"),
    "collab.rejected": Kind("عضویت در کار مشترک تأیید نشد", NotificationLevel.NORMAL, "/collab/"),
    "collab.closed": Kind("کار مشترک بسته شد", NotificationLevel.NORMAL, "/collab/{ref_id}/"),
    "announcement.new": Kind("اعلان عمومی تازه", NotificationLevel.IMPORTANT, "/announcements/{ref_id}/"),
    "announcement.reminder": Kind(
        "یادآوری: اعلانی منتظر «خواندم» شماست", NotificationLevel.IMPORTANT, "/announcements/{ref_id}/"
    ),
    "announcement.grant": Kind(
        "اجازه ارسال اعلان عمومی به شما داده شد", NotificationLevel.NORMAL, "/announcements/"
    ),
    "chat.direct": Kind("پیام تازه در گفتگوی شما", NotificationLevel.NORMAL, "/chat/{ref_id}/"),
    "chat.mention": Kind("کسی در گفتگو به شما اشاره کرد", NotificationLevel.IMPORTANT, "/chat/{ref_id}/"),
}


def url_for(notification: Notification) -> str:
    kind = KINDS.get(notification.kind)
    if kind is None:
        return "/notifications/"
    return kind.url.format(ref_id=notification.ref_id) if "{ref_id}" in kind.url else kind.url


def notify(
    person: Person | int | None,
    kind: str,
    *,
    ref: Any = None,
    ref_type: str = "",
    ref_id: str | int = "",
    level: str | None = None,
) -> Notification | None:
    """Create one notification inside the caller's transaction and deliver it after commit."""
    if person is None:
        return None
    if kind not in KINDS:
        raise ValueError(f"Unknown notification kind: {kind}")
    if not connection.in_atomic_block:
        raise RuntimeError("notify must run inside the caller's transaction.")
    spec = KINDS[kind]
    if ref is not None:
        ref_type = ref_type or ref._meta.label_lower
        ref_id = ref_id or ref.pk
    person_id = person if isinstance(person, int) else person.pk
    from core.rls import system_context

    with system_context():  # trusted server code writes into someone else's inbox
        note = Notification.objects.create(
            person_id=person_id,
            kind=kind,
            level=level or spec.level,
            title=spec.title,
            ref_type=ref_type,
            ref_id=str(ref_id),
        )
    from core.delivery import schedule_delivery

    transaction.on_commit(lambda: schedule_delivery(note.pk))
    return note


def notify_many(people: list[Any], kind: str, **kwargs: Any) -> int:
    seen: set[int] = set()
    for person in people:
        pid = person if isinstance(person, int) else getattr(person, "pk", None)
        if pid is None or pid in seen:
            continue
        seen.add(pid)
        notify(pid, kind, **kwargs)
    return len(seen)


# 2026-12-15 owner: everything about work (requests, tasks, approvals, forms, letters...) is listed on
# the «کارها» page, not under the bell; messages only light a red dot on «پیام‌ها». The bell keeps
# the rest (announcements, security, system, reports). Push to the phone is unchanged for all kinds.
WORK_PREFIXES = (
    "request.", "task.", "followup.", "delay.", "handover.", "duty.",
    "colleague.", "collab.", "form.", "letter.",
)  # fmt: skip
CHAT_PREFIXES = ("chat.",)


def _starts(prefixes: tuple[str, ...]) -> Q:
    q = Q()
    for prefix in prefixes:
        q |= Q(kind__startswith=prefix)
    return q


def work_filter() -> Q:
    return _starts(WORK_PREFIXES)


def bell_filter() -> Q:
    return ~_starts(WORK_PREFIXES + CHAT_PREFIXES)


def unread_count(person: Person) -> int:
    """Unread notifications under the bell (work and chat ones are counted elsewhere)."""
    return Notification.objects.filter(bell_filter(), person=person, read_at__isnull=True).count()


def unread_work(person: Person) -> int:
    """New work items for the red badge on «کارها»."""
    return Notification.objects.filter(work_filter(), person=person, read_at__isnull=True).count()
