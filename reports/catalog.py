"""The six reports of section 14.2. Each one only counts what its viewer may see."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.utils import timezone

from core.rls import rls_context, system_context
from org.access import can
from reports.base import (
    Cell,
    Filters,
    Record,
    Report,
    ReportError,
    Table,
    average,
    link,
    percent,
    register,
    visible_current,
    visible_to,
)

if TYPE_CHECKING:
    from identity.models import Person

OPEN_REQUEST = ("submitted", "approved", "assigned", "seen", "in_progress", "returned")
OPEN_TASK = ("assigned", "seen", "in_progress")


def _supervisor_up(person: Person) -> bool:
    return any(can(person, p) for p in ("report.unit", "report.management", "report.summary"))


def _request_types() -> list[tuple[str, str]]:
    from work.models import RequestType

    return [
        (t.code, t.name) for t in RequestType.objects.filter(deleted_at__isnull=True).order_by("sort_order")
    ]


# --- 1. وضعیت درخواست‌ها ------------------------------------------------------------------------


def _requests(person: Person, f: Filters) -> Any:
    from work.models import Request

    qs = Request.objects.filter(**f.window("created_at"))
    if f.unit_id:
        qs = qs.filter(unit_id=f.unit_id)
    if f.kind:
        qs = qs.filter(type__code=f.kind)
    if f.person_id:
        qs = qs.filter(requester_id=f.person_id)
    return visible_to(qs, "kh_can_see_request", person)


def _late_request_ids(qs: Any) -> set[int]:
    from work.models import Task

    now = timezone.now()
    late = set(qs.filter(status__in=OPEN_REQUEST, due_at__lt=now).values_list("pk", flat=True))
    late |= set(
        Task.objects.filter(request_id__in=qs.values("pk"))
        .filter(Q(is_delayed=True) | Q(status__in=OPEN_TASK, due_at__lt=now))
        .values_list("request_id", flat=True)
    )
    return late


def _request_metric(qs: Any, metric: str) -> Any:
    if metric == "open":
        return qs.filter(status__in=OPEN_REQUEST)
    if metric == "pending":
        return qs.filter(status="submitted")
    if metric == "late":
        return qs.filter(pk__in=_late_request_ids(qs))
    return qs


def build_request_status(person: Person, f: Filters) -> list[Table]:
    with system_context():
        rows = list(_requests(person, f).select_related("type", "unit"))
        late = _late_request_ids(_requests(person, f))
    cols = ["", "باز", "در انتظار تأیید", "دارای تأخیر", "کل"]
    tables = []
    for title, key in (("به‌تفکیک نوع", "type"), ("به‌تفکیک واحد", "unit")):
        groups: dict[str, list[Any]] = defaultdict(list)
        labels: dict[str, str] = {}
        for r in rows:
            gid = r.type.code if key == "type" else str(r.unit_id or "")
            labels[gid] = r.type.name if key == "type" else (r.unit.name if r.unit else "بدون واحد")
            groups[gid].append(r)
        table = Table(title, [("نوع" if key == "type" else "واحد"), *cols[1:]])
        for gid, items in sorted(groups.items(), key=lambda kv: labels[kv[0]]):
            group = f"{key}:{gid}"
            counts = {
                "open": sum(1 for r in items if r.status in OPEN_REQUEST),
                "pending": sum(1 for r in items if r.status == "submitted"),
                "late": sum(1 for r in items if r.pk in late),
                "all": len(items),
            }
            table.rows.append(
                [Cell(labels[gid])] + [Cell(n, link("requests", f, m, group)) for m, n in counts.items()]
            )
        tables.append(table)
    return tables


def _group_filter(qs: Any, group: str) -> Any:
    key, _, gid = group.partition(":")
    if key == "type" and gid:
        return qs.filter(type__code=gid)
    if key == "unit":
        return qs.filter(unit_id=int(gid)) if gid.isdigit() else qs.filter(unit__isnull=True)
    return qs


def drill_requests(person: Person, f: Filters, metric: str, group: str) -> list[Record]:
    with system_context():
        qs = _request_metric(_group_filter(_requests(person, f), group), metric)
        return [
            Record(f"{r.type.name} #{r.pk}", f"/requests/{r.pk}/", r.created_at, r.get_status_display())
            for r in qs.select_related("type").order_by("-created_at")[:500]
        ]


# --- 2. زمان پاسخ -------------------------------------------------------------------------------


def build_response_time(person: Person, f: Filters) -> list[Table]:
    from work.models import Task

    with system_context():
        reqs = list(_requests(person, f).select_related("type"))
        tasks = list(Task.objects.filter(request_id__in=[r.pk for r in reqs]).select_related("request__type"))
    by_type: dict[str, dict[str, list[timedelta]]] = defaultdict(lambda: defaultdict(list))
    names: dict[str, str] = {}
    for r in reqs:
        names[r.type.code] = r.type.name
        if r.approved_at and not r.skipped_approval:
            by_type[r.type.code]["approve"].append(r.approved_at - r.created_at)
    for t in tasks:
        code = t.request.type.code if t.request else ""
        if t.seen_at:
            by_type[code]["seen"].append(t.seen_at - t.assigned_at)
        if t.done_at:
            by_type[code]["done"].append(t.done_at - t.assigned_at)
    table = Table(
        "میانگین زمان‌ها به‌تفکیک نوع",
        ["نوع", "میانگین زمان تأیید", "میانگین زمان دیدن", "میانگین زمان انجام", "تعداد"],
        note="زمان‌ها از لحظه ثبت یا ارجاع حساب می‌شود؛ عدد را کنار بافت ببینید (مرخصی، خرابی، کمبود قطعه).",
    )
    for code, name in sorted(names.items(), key=lambda kv: kv[1]):
        m = by_type[code]
        count = sum(1 for r in reqs if r.type.code == code)
        table.rows.append(
            [
                Cell(name),
                Cell(average(m["approve"])),
                Cell(average(m["seen"])),
                Cell(average(m["done"])),
                Cell(count, link("response", f, "all", f"type:{code}")),
            ]
        )
    return [table]


# --- 3. تحویل شیفت ------------------------------------------------------------------------------


def _handovers(person: Person, f: Filters) -> Any:
    from shift.models import Handover

    qs = Handover.objects.filter(**f.window("due_at"))
    if f.unit_id:
        qs = qs.filter(unit_id=f.unit_id)
    if f.person_id:
        qs = qs.filter(from_person_id=f.person_id)
    return visible_to(qs, "kh_can_see_handover", person)


def _handover_delays(handover_ids: list[int], receipts: list[Any]) -> list[int]:
    """Handover id of every delay record: late submission (on the handover) or late reading (on a receipt)."""
    from shift.models import DelayKind, DelayRecord

    by_receipt = {r.pk: r.handover_id for r in receipts}
    out = list(
        DelayRecord.objects.filter(
            ref_type="shift.handover", ref_id__in=handover_ids, kind=DelayKind.HANDOVER_LATE
        ).values_list("ref_id", flat=True)
    )
    out += [
        by_receipt[rid]
        for rid in DelayRecord.objects.filter(
            ref_type="shift.handoverreceipt", ref_id__in=list(by_receipt), kind=DelayKind.READ_LATE
        ).values_list("ref_id", flat=True)
    ]
    return out


def build_handover(person: Person, f: Filters) -> list[Table]:
    from shift.models import HandoverReceipt

    with system_context():
        rows = list(_handovers(person, f).select_related("unit"))
        receipts = list(HandoverReceipt.objects.filter(handover_id__in=[h.pk for h in rows]))
        delays = _handover_delays([h.pk for h in rows], receipts)
    by_unit: dict[int, list[Any]] = defaultdict(list)
    for h in rows:
        by_unit[h.unit_id].append(h)
    table = Table(
        "تحویل شیفت به‌تفکیک واحد",
        ["واحد", "تعداد", "به‌موقع", "درصد به‌موقع", "خوانده‌شده", "تأخیرها"],
    )
    for unit_id, items in sorted(by_unit.items(), key=lambda kv: kv[1][0].unit.name):
        ids = {h.pk for h in items}
        on_time = sum(1 for h in items if h.submitted_at and h.submitted_at <= h.due_at)
        mine = [r for r in receipts if r.handover_id in ids]
        read = sum(1 for r in mine if r.read_at)
        group = f"unit:{unit_id}"
        table.rows.append(
            [
                Cell(items[0].unit.name),
                Cell(len(items), link("handover", f, "all", group)),
                Cell(on_time, link("handover", f, "on_time", group)),
                Cell(percent(on_time, len(items))),
                Cell(f"{read}/{len(mine)}"),
                Cell(sum(1 for hid in delays if hid in ids), link("handover", f, "late", group)),
            ]
        )
    return [table]


def drill_handover(person: Person, f: Filters, metric: str, group: str) -> list[Record]:
    from shift.models import HandoverReceipt

    with system_context():
        qs = _handovers(person, f).select_related("shift", "from_person")
        key, _, gid = group.partition(":")
        if key == "unit" and gid.isdigit():
            qs = qs.filter(unit_id=int(gid))
        items = list(qs.order_by("-due_at")[:500])
        if metric == "on_time":
            items = [h for h in items if h.submitted_at and h.submitted_at <= h.due_at]
        elif metric == "late":
            ids = [h.pk for h in items]
            late = set(_handover_delays(ids, list(HandoverReceipt.objects.filter(handover_id__in=ids))))
            items = [h for h in items if h.pk in late]
        return [
            Record(f"تحویل شیفت {h.shift.name}", f"/handover/{h.pk}/", h.due_at, h.get_status_display())
            for h in items
        ]


# --- 4. سابقه فرد -------------------------------------------------------------------------------


def may_see_history(viewer: Person, target_id: int) -> bool:
    """Self, or the direct manager and the chain above holding «دیدن سابقه افراد» (off in every template)."""
    if viewer.pk == target_id:
        return True
    from identity.models import Person as PersonModel
    from org.visibility import can_see_person

    target = PersonModel.objects.filter(pk=target_id).first()
    return target is not None and can(viewer, "memo.view_person") and can_see_person(viewer, target)


def history_tables(target: Person, f: Filters) -> list[Table]:
    from shift.models import DelayRecord, DelayStatus
    from work.models import Task

    now = timezone.now()
    with system_context():
        tasks = list(Task.objects.filter(assigned_to=target, **f.window("assigned_at")))
        delays = list(DelayRecord.objects.filter(person=target, **f.window("due_at")).order_by("-due_at"))
    done = [t for t in tasks if t.done_at]
    overdue = [t for t in tasks if t.status in OPEN_TASK and t.due_at and t.due_at < now]
    seen_times = [t.seen_at - t.assigned_at for t in tasks if t.seen_at]
    summary = Table("خلاصه", ["", "مقدار"])
    q = f.query(person=str(target.pk))
    summary.rows = [
        [Cell("کارهای انجام‌شده"), Cell(len(done), f"/reports/person/list/?{q}&metric=done")],
        [Cell("کارهای معوق"), Cell(len(overdue), f"/reports/person/list/?{q}&metric=overdue")],
        [Cell("تأخیرها"), Cell(len(delays))],
        [Cell("تأخیرهای با دلیل"), Cell(sum(1 for d in delays if d.status == DelayStatus.EXCUSED))],
        [Cell("میانگین زمان دیدن کار"), Cell(average(seen_times))],
    ]
    detail = Table(
        "تأخیرها و بافت آن‌ها",
        ["نوع", "مهلت", "وضعیت", "دلیل"],
        note="گزارش برای پیدا کردن گیرها و بهبود روند است، نه تنبیه.",
    )
    from core.templatetags.fa import format_jdatetime

    for d in delays[:200]:
        detail.rows.append(
            [
                Cell(d.get_kind_display()),
                Cell(format_jdatetime(d.due_at)),
                Cell(d.get_status_display()),
                Cell(d.reason),
            ]
        )
    return [summary, detail]


def build_person(person: Person, f: Filters) -> list[Table]:
    from identity.models import Person as PersonModel

    target_id = f.person_id or person.pk
    if not may_see_history(person, target_id):
        raise ReportError("شما اجازه دیدن سابقه این فرد را ندارید.")
    target = PersonModel.objects.get(pk=target_id)
    if target_id != person.pk:
        from core.recordviews import PERSON_HISTORY, record_view

        record_view(person, PERSON_HISTORY, target_id)
    return history_tables(target, f)


def drill_person(person: Person, f: Filters, metric: str, group: str) -> list[Record]:
    from work.models import Task

    target_id = f.person_id or person.pk
    if not may_see_history(person, target_id):
        return []
    now = timezone.now()
    with system_context():
        qs = Task.objects.filter(assigned_to_id=target_id, **f.window("assigned_at"))
        if metric == "done":
            qs = qs.filter(done_at__isnull=False)
        else:
            qs = qs.filter(status__in=OPEN_TASK, due_at__lt=now)
        return [
            Record(t.title, f"/tasks/{t.pk}/", t.assigned_at, t.get_status_display())
            for t in qs.order_by("-assigned_at")[:500]
        ]


# --- 5. فرم‌ها و نامه‌ها ---------------------------------------------------------------------------


def _forms_allowed(person: Person) -> bool:
    return can(person, "report.management") or can(person, "letter.archive")


def build_forms_letters(person: Person, f: Filters) -> list[Table]:
    from forms.models import Submission, SubmissionStep
    from letters.models import Letter, LetterRecipient

    with rls_context(person.pk):
        subs = Submission.objects.exclude(status="draft").filter(**f.window("signed_at"))
        if f.person_id:
            subs = subs.filter(submitter_id=f.person_id)
        subs_list = list(visible_current(subs, "kh_can_see_submission").select_related("form_version__form"))
        letters = Letter.objects.exclude(status="draft").filter(**f.window("sent_at"))
        letter_list = list(visible_current(letters, "kh_can_see_letter"))
    with system_context():
        pending_steps = set(
            SubmissionStep.objects.filter(
                submission_id__in=[s.pk for s in subs_list], decision="pending"
            ).values_list("submission_id", flat=True)
        )
        unanswered = set(
            LetterRecipient.objects.filter(
                letter_id__in=[x.pk for x in letter_list], kind="to", status__in=("new", "seen")
            ).values_list("letter_id", flat=True)
        )
    forms = Table("فرم‌ها", ["فرم", "کل", "در حال بررسی", "تأییدشده", "رد شده", "بی‌پاسخ"])
    by_form: dict[int, list[Any]] = defaultdict(list)
    for s in subs_list:
        by_form[s.form_version.form_id].append(s)
    for form_id, items in sorted(by_form.items(), key=lambda kv: kv[1][0].form_version.form.title):
        group = f"form:{form_id}"
        forms.rows.append(
            [
                Cell(items[0].form_version.form.title),
                Cell(len(items), link("forms_letters", f, "forms", group)),
                Cell(sum(1 for s in items if s.status in ("signed", "in_review"))),
                Cell(sum(1 for s in items if s.status == "approved")),
                Cell(sum(1 for s in items if s.status == "rejected")),
                Cell(
                    sum(1 for s in items if s.pk in pending_steps),
                    link("forms_letters", f, "unanswered", group),
                ),
            ]
        )
    letters_t = Table("نامه‌ها", ["نوع", "کل", "لغو شده", "بی‌پاسخ", "مهلت پاسخ گذشته"])
    now = timezone.now()
    for kind, label in (("internal", "داخلی"), ("incoming", "وارده")):
        items = [x for x in letter_list if x.kind == kind]
        group = f"letter:{kind}"
        letters_t.rows.append(
            [
                Cell(label),
                Cell(len(items), link("forms_letters", f, "letters", group)),
                Cell(sum(1 for x in items if x.status == "cancelled")),
                Cell(
                    sum(1 for x in items if x.pk in unanswered), link("forms_letters", f, "unanswered", group)
                ),
                Cell(sum(1 for x in items if x.pk in unanswered and x.reply_due_at and x.reply_due_at < now)),
            ]
        )
    return [forms, letters_t]


def drill_forms_letters(person: Person, f: Filters, metric: str, group: str) -> list[Record]:
    from forms.models import Submission, SubmissionStep
    from letters.models import Letter, LetterRecipient

    key, _, gid = group.partition(":")
    with rls_context(person.pk):
        if key == "form" and gid.isdigit():
            qs = Submission.objects.exclude(status="draft").filter(
                form_version__form_id=int(gid), **f.window("signed_at")
            )
            items = list(visible_current(qs, "kh_can_see_submission").select_related("form_version__form"))
            if metric == "unanswered":
                with system_context():
                    pending = set(
                        SubmissionStep.objects.filter(
                            submission_id__in=[s.pk for s in items], decision="pending"
                        ).values_list("submission_id", flat=True)
                    )
                items = [s for s in items if s.pk in pending]
            return [
                Record(s.form_version.form.title, f"/forms/s/{s.pk}/", s.signed_at, s.get_status_display())
                for s in items[:500]
            ]
        if key == "letter":
            lq = Letter.objects.exclude(status="draft").filter(kind=gid, **f.window("sent_at"))
            letters = list(visible_current(lq, "kh_can_see_letter"))
            if metric == "unanswered":
                with system_context():
                    open_ids = set(
                        LetterRecipient.objects.filter(
                            letter_id__in=[x.pk for x in letters], kind="to", status__in=("new", "seen")
                        ).values_list("letter_id", flat=True)
                    )
                letters = [x for x in letters if x.pk in open_ids]
            return [
                Record(f"{x.number_text} {x.subject}", f"/letters/{x.pk}/", x.sent_at, x.get_status_display())
                for x in letters[:500]
            ]
    return []


# --- 6. فعالیت سیستم ----------------------------------------------------------------------------

ACTIVITY_GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "logins": ("ورودها", ("login", "logout")),
    "structure": (
        "تغییرات ساختار",
        ("position.", "unit.", "org.", "person.position", "template", "permission", "bulk.", "config."),
    ),
    "prints": ("چاپ‌ها", ("print.",)),
}


def _activity(f: Filters, group: str) -> Any:
    from core.models import ActivityEvent

    _title, prefixes = ACTIVITY_GROUPS[group]
    cond = Q()
    for p in prefixes:
        cond |= Q(action__startswith=p)
    qs = ActivityEvent.objects.filter(cond, **f.window("at"))
    if f.person_id:
        qs = qs.filter(actor_id=f.person_id)
    return qs


def build_activity(person: Person, f: Filters) -> list[Table]:
    table = Table(
        "فعالیت سیستم (ممیزی)",
        ["گروه", "تعداد", "نمونه کارها"],
        note="فقط وقوع اقدام نشان داده می‌شود، نه محتوا.",
    )
    with system_context():
        for key, (title, _p) in ACTIVITY_GROUPS.items():
            qs = _activity(f, key)
            actions = sorted(set(qs.values_list("action", flat=True)[:2000]))[:6]
            table.rows.append(
                [Cell(title), Cell(qs.count(), link("activity", f, "all", key)), Cell("، ".join(actions))]
            )
    return [table]


def drill_activity(person: Person, f: Filters, metric: str, group: str) -> list[Record]:
    if group not in ACTIVITY_GROUPS:
        return []
    from chat.services import directory

    with system_context():
        events = list(_activity(f, group).order_by("-at")[:500])
    names = directory(e.actor_id for e in events if e.actor_id)
    return [
        Record(f"{e.action} · {names[e.actor_id].full_name if e.actor_id in names else 'سیستم'}", "", e.at)
        for e in events
    ]


def _audit(person: Person) -> bool:
    return can(person, "audit.view")


register(
    Report(
        "requests",
        "وضعیت درخواست‌ها",
        "سرپرست به بالا (در دامنه خود)",
        _supervisor_up,
        build_request_status,
        drill_requests,
        _request_types,
    )
)
register(
    Report(
        "response",
        "زمان پاسخ",
        "سرپرست به بالا",
        _supervisor_up,
        build_response_time,
        drill_requests,
        _request_types,
    )
)
register(Report("handover", "تحویل شیفت", "سرپرست به بالا", _supervisor_up, build_handover, drill_handover))
register(
    Report(
        "person",
        "سابقه فرد",
        "خود فرد، مدیر مستقیم و زنجیره بالادست",
        lambda p: True,
        build_person,
        drill_person,
    )
)
register(
    Report(
        "forms_letters",
        "فرم‌ها و نامه‌ها",
        "مدیر و دبیرخانه (در دامنه)",
        _forms_allowed,
        build_forms_letters,
        drill_forms_letters,
    )
)
register(
    Report("activity", "فعالیت سیستم", "ادمین و مدیرعامل (ممیزی)", _audit, build_activity, drill_activity)
)
