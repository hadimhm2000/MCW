"""Timeline of one record (section 14.1): who did what and when, how long each step waited,
and where the record is waiting now. Built only from `activity_events`.

Each kind registers how to find its events, who may see it and what its title is; the
visibility test is always the database function of that record (RLS rules), so a timeline is
never wider than the record itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.db import connection
from django.db.models import Q
from django.utils import timezone

from core.models import ActivityEvent
from core.rls import rls_context, system_context

if TYPE_CHECKING:
    from identity.models import Person

LABELS = {
    "request.submitted": "ثبت شد",
    "request.approved": "تأیید سرپرست",
    "request.rejected": "رد شد",
    "request.assigned": "ارجاع شد",
    "request.seen": "دیده شد",
    "request.in_progress": "در حال انجام",
    "request.returned": "بازگردانده شد",
    "request.done": "انجام شد",
    "request.closed": "بسته شد",
    "request.cancelled": "لغو شد",
    "request.reopened": "درخواست‌دهنده برگرداند",
    "task.assigned": "ارجاع به یک نفر",
    "task.seen": "مشاهده کردم",
    "task.declined": "نمی‌توانم",
    "task.done": "انجام و تکمیل شد",
    "task.returned_to_supervisor": "برگشت به سرپرست",
    "task.reassigned": "واگذاری به فرد دیگر",
    "task.handed_over": "تحویل به شیفت بعد",
    "task.delayed": "تأخیر ثبت شد",
    "submission.started": "شروع پر کردن",
    "submission.saved": "ذخیره پیش‌نویس",
    "submission.sent": "امضا و ارسال شد",
    "submission.step.opened": "رسید به مرحله تأیید",
    "submission.step.seen": "دیده شد",
    "submission.step.decided": "تصمیم مرحله ثبت شد",
    "submission.approved": "تأیید شد",
    "submission.rejected": "رد شد",
    "submission.cancelled": "لغو شد",
    "letter.draft.saved": "پیش‌نویس ذخیره شد",
    "letter.sent": "امضا و ارسال شد",
    "letter.registered": "نامه وارده ثبت شد",
    "letter.seen": "دیده شد",
    "letter.forwarded": "ارجاع شد",
    "letter.replied": "پاسخ داده شد",
    "letter.archived": "بایگانی شد",
    "letter.cancelled": "لغو شد",
    "handover.opened": "تحویل شیفت باز شد",
    "handover.item_added": "مورد تازه اضافه شد",
    "handover.item_noted": "توضیح اضافه شد",
    "handover.submitted": "تحویل ثبت شد",
    "handover.read": "خوانده شد",
    "handover.confirmed": "تأیید سرپرست",
}
OTHER = "اقدام ثبت شد"


@dataclass
class Step:
    at: datetime
    label: str
    actor: str
    waited: timedelta | None  # time since the previous step


@dataclass
class Timeline:
    kind: str
    object_id: int
    title: str
    url: str
    steps: list[Step] = field(default_factory=list)
    finished: bool = False
    waiting_since: datetime | None = None
    waiting_for: timedelta | None = None
    longest: Step | None = None  # the step that waited longest (where it got stuck)


@dataclass(frozen=True)
class Source:
    label: str
    visible: Callable[[Person, int], bool]
    events: Callable[[int], Q]
    describe: Callable[[int], tuple[str, str, bool] | None]  # (title, url, finished)


SOURCES: dict[str, Source] = {}


def register(kind: str, source: Source) -> None:
    SOURCES[kind] = source


def _sql_visible(function: str) -> Callable[[Person, int], bool]:
    def check(person: Person, pk: int) -> bool:
        with connection.cursor() as cur:
            cur.execute(f"SELECT {function}(%s, %s)", [person.pk, pk])
            row = cur.fetchone()
        return bool(row and row[0])

    return check


def _current_visible(function: str) -> Callable[[Person, int], bool]:
    """For functions that read kh_current_person() (forms, letters)."""

    def check(person: Person, pk: int) -> bool:
        with rls_context(person.pk), connection.cursor() as cur:
            cur.execute(f"SELECT {function}(%s)", [pk])
            row = cur.fetchone()
        return bool(row and row[0])

    return check


def _request_events(pk: int) -> Q:
    from work.models import Task

    task_ids = [str(t) for t in Task.objects.filter(request_id=pk).values_list("pk", flat=True)]
    return Q(object_type="work.request", object_id=str(pk)) | Q(
        object_type="work.task", object_id__in=task_ids
    )


def _describe_request(pk: int) -> tuple[str, str, bool] | None:
    from work.models import Request, RequestStatus

    r = Request.objects.select_related("type").filter(pk=pk).first()
    if r is None:
        return None
    done = r.status in (
        RequestStatus.DONE,
        RequestStatus.CLOSED,
        RequestStatus.CANCELLED,
        RequestStatus.REJECTED,
    )
    return f"{r.type.name} #{pk}", f"/requests/{pk}/", done


def _describe_task(pk: int) -> tuple[str, str, bool] | None:
    from work.models import Task, TaskStatus

    t = Task.objects.filter(pk=pk).first()
    if t is None:
        return None
    return t.title, f"/tasks/{pk}/", t.status in (TaskStatus.DONE, TaskStatus.CLOSED)


def _describe_submission(pk: int) -> tuple[str, str, bool] | None:
    from forms.models import Submission, SubmissionStatus

    s = Submission.objects.select_related("form_version__form").filter(pk=pk).first()
    if s is None:
        return None
    done = s.status in (SubmissionStatus.APPROVED, SubmissionStatus.REJECTED, SubmissionStatus.CANCELLED)
    return s.form_version.form.title, f"/forms/s/{pk}/", done


def _describe_letter(pk: int) -> tuple[str, str, bool] | None:
    from letters.models import Letter, LetterStatus

    x = Letter.objects.filter(pk=pk).first()
    if x is None:
        return None
    return x.subject, f"/letters/{pk}/", x.status != LetterStatus.SENT


def _describe_handover(pk: int) -> tuple[str, str, bool] | None:
    from shift.models import Handover, HandoverStatus

    h = Handover.objects.select_related("shift").filter(pk=pk).first()
    if h is None:
        return None
    return f"تحویل شیفت {h.shift.name}", f"/handover/{pk}/", h.status != HandoverStatus.OPEN


def _simple(object_type: str) -> Callable[[int], Q]:
    return lambda pk: Q(object_type=object_type, object_id=str(pk))


register("request", Source("درخواست", _sql_visible("kh_can_see_request"), _request_events, _describe_request))
register("task", Source("کار", _sql_visible("kh_can_see_task"), _simple("work.task"), _describe_task))
register(
    "submission",
    Source(
        "فرم", _current_visible("kh_can_see_submission"), _simple("forms.submission"), _describe_submission
    ),
)
register(
    "letter",
    Source("نامه", _current_visible("kh_can_see_letter"), _simple("letters.letter"), _describe_letter),
)
register(
    "handover",
    Source("تحویل شیفت", _sql_visible("kh_can_see_handover"), _simple("shift.handover"), _describe_handover),
)


def build(person: Person, kind: str, object_id: int, now: datetime | None = None) -> Timeline | None:
    """None when the kind is unknown, the record is missing or the person may not see it."""
    source = SOURCES.get(kind)
    if source is None or not source.visible(person, object_id):
        return None
    with system_context():
        described = source.describe(object_id)
        if described is None:
            return None
        events = list(ActivityEvent.objects.filter(source.events(object_id)).order_by("at", "id"))
    from chat.services import directory

    names = directory(e.actor_id for e in events if e.actor_id)
    title, url, finished = described
    line = Timeline(kind, object_id, title, url, finished=finished)
    previous: datetime | None = None
    for e in events:
        if e.action.endswith(".saved"):  # autosaves are not steps
            continue
        actor = names[e.actor_id].full_name if e.actor_id in names else "سیستم"
        step = Step(e.at, LABELS.get(e.action, OTHER), actor, (e.at - previous) if previous else None)
        line.steps.append(step)
        previous = e.at
        if step.waited is not None and (
            line.longest is None or step.waited > (line.longest.waited or timedelta())
        ):
            line.longest = step
    if not finished and previous is not None:
        line.waiting_since = previous
        line.waiting_for = (now or timezone.now()) - previous
    return line


def steps_for(person: Person, kind: str, object_id: int) -> list[Step]:
    line = build(person, kind, object_id)
    return line.steps if line else []


def kinds() -> list[tuple[str, str]]:
    return [(k, s.label) for k, s in SOURCES.items()]


__all__: list[Any] = ["LABELS", "Source", "Step", "Timeline", "build", "kinds", "register", "steps_for"]
