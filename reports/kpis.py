"""KPI measurements of the pilot (map section 20, «شاخص‌ها»). Factory-wide totals only: no names.

Each indicator is shown for the chosen period next to the previous period of the same length,
so «کاهش» or «افزایش» is visible. The 30-second release test is measured by hand with the
pilot feedback form (docs_fa/pilot_guide.md).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.utils import timezone

from core.rls import system_context
from org.access import can
from reports.base import Cell, Filters, Report, Table, average, percent, register

if TYPE_CHECKING:
    from identity.models import Person


def _allowed(person: Person) -> bool:
    return can(person, "report.summary") or can(person, "report.management")


def _period(f: Filters) -> tuple[datetime, datetime]:
    window = f.window("x")
    end = window.get("x__lt") or timezone.now()
    start = window.get("x__gte") or end - timedelta(days=30)
    return start, end


def _measure(start: datetime, end: datetime) -> dict[str, object]:
    from core.models import ActivityEvent
    from forms.models import Form, PrintLog, Submission
    from identity.models import Person as PersonModel
    from shift.models import Handover, HandoverReceipt
    from work.models import Request, Task

    span = {"gte": start, "lt": end}
    active_people = PersonModel.objects.filter(deleted_at__isnull=True, status="active").count()
    week_start = max(start, end - timedelta(days=7))
    weekly = (
        ActivityEvent.objects.filter(at__gte=week_start, at__lt=end, actor__isnull=False)
        .values("actor_id")
        .distinct()
        .count()
    )
    reqs = list(Request.objects.filter(created_at__gte=span["gte"], created_at__lt=span["lt"]))
    first_assign: dict[int, datetime] = {}
    done_at: dict[int, datetime] = {}
    for t in Task.objects.filter(request_id__in=[r.pk for r in reqs]).order_by("assigned_at"):
        if t.request_id is None:
            continue
        first_assign.setdefault(t.request_id, t.assigned_at)
        if t.done_at:
            done_at[t.request_id] = max(done_at.get(t.request_id, t.done_at), t.done_at)
    to_assign = [first_assign[r.pk] - r.created_at for r in reqs if r.pk in first_assign]
    to_done = [done_at[r.pk] - r.created_at for r in reqs if r.pk in done_at]
    hos = list(Handover.objects.filter(due_at__gte=span["gte"], due_at__lt=span["lt"]))
    on_time = sum(1 for h in hos if h.submitted_at and h.submitted_at <= h.due_at)
    receipts = HandoverReceipt.objects.filter(handover_id__in=[h.pk for h in hos])
    return {
        "weekly_active": percent(weekly, active_people),
        "requests": len(reqs),
        "to_assign": average(to_assign),
        "to_done": average(to_done),
        "handover_on_time": percent(on_time, len(hos)),
        "handover_read": percent(receipts.filter(read_at__isnull=False).count(), receipts.count()),
        "forms_live": Form.objects.filter(status="published").count(),
        "submissions": Submission.objects.exclude(status="draft")
        .filter(signed_at__gte=span["gte"], signed_at__lt=span["lt"])
        .count(),
        "prints": PrintLog.objects.filter(at__gte=span["gte"], at__lt=span["lt"]).count(),
    }


ROWS = (
    ("پذیرش", "کاربران فعال هفتگی (هدف بالای ۸۰٪)", "weekly_active"),
    ("سرعت", "تعداد درخواست‌ها", "requests"),
    ("سرعت", "میانگین زمان از ثبت تا ارجاع", "to_assign"),
    ("سرعت", "میانگین زمان از ثبت تا انجام", "to_done"),
    ("شیفت", "تحویل شیفت به‌موقع", "handover_on_time"),
    ("شیفت", "تحویل شیفت خوانده‌شده", "handover_read"),
    ("کاغذ", "فرم‌های دیجیتال فعال", "forms_live"),
    ("کاغذ", "فرم‌های پرشده در این دوره", "submissions"),
    ("کاغذ", "چاپ‌های رسمی (هدف: کاهش)", "prints"),
)


def build_kpis(person: Person, f: Filters) -> list[Table]:
    start, end = _period(f)
    with system_context():
        now_values = _measure(start, end)
        before = _measure(start - (end - start), start)
    table = Table(
        "شاخص‌های پایلوت",
        ["گروه", "شاخص", "این دوره", "دوره قبل"],
        note="آزمون عرضه (۹۰٪ ثبت درخواست بدون راهنما در ۳۰ ثانیه) با فرم بازخورد پایلوت و زمان‌سنج سنجیده می‌شود.",
    )
    for group, label, key in ROWS:
        table.rows.append([Cell(group), Cell(label), Cell(now_values[key]), Cell(before[key])])
    return [table]


register(Report("kpis", "شاخص‌های پایلوت", "مدیران و بالادستی", _allowed, build_kpis))
