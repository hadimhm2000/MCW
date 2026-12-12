"""Reports, archive, timelines and «سابقه من» pages (step 3.11). Every view checks rights itself."""

from __future__ import annotations

from typing import Any

from django.contrib import messages as flash
from django.core.exceptions import PermissionDenied
from django.db.models import BooleanField
from django.db.models.expressions import RawSQL
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.activity import log_event
from core.models import ReportSchedule
from core.permissions import require_login
from core.recordviews import viewers_of
from core.rls import system_context
from identity.models import Person
from org.access import can
from org.models import Unit
from reports import archive, base, catalog, schedules, timeline
from work.views import header_context

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
WHAT_IS_RECORDED = (
    "هر اقدام کاری شما (ثبت، تأیید، ارجاع، «مشاهده کردم»، «انجام شد»، امضا، چاپ، تحویل شیفت) با زمان آن ثبت می‌شود. "
    "مکان شما و کارهای بیرون از سامانه ثبت نمی‌شود و محتوای گفتگوهای خصوصی در هیچ گزارشی نمی‌آید. "
    "شما سابقه خودتان را می‌بینید و می‌بینید چه کسی و کی آن را باز کرده است."
)


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _base(person: Person) -> dict[str, Any]:
    return {"nav": "me", **header_context(person)}


def _not_found(request: HttpRequest) -> HttpResponse:
    return render(request, "chat/not_found.html", {"nav": "me"}, status=404)


def _units() -> list[Unit]:
    return list(Unit.objects.filter(deleted_at__isnull=True).order_by("sort_order", "name"))


def _people_in_scope(person: Person) -> list[Person]:
    """People whose history this person may open (only with «دیدن سابقه افراد»)."""
    if not can(person, "memo.view_person"):
        return []
    visible = RawSQL("kh_can_see_person(%s, persons.id)", [person.pk], output_field=BooleanField())
    with system_context():
        return list(
            Person.objects.annotate(v=visible)
            .filter(v=True, deleted_at__isnull=True)
            .order_by("last_name")[:500]
        )


@require_login
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    return render(request, "reports/index.html", {"reports": base.available(person), **_base(person)})


def _load(request: HttpRequest, key: str) -> tuple[base.Report, base.Filters | None, str]:
    person = _person(request)
    report = base.get(person, key)
    if report is None:
        raise PermissionDenied
    try:
        return report, base.Filters.parse(request.GET), ""
    except ValueError as exc:
        return report, None, str(exc)


@require_login
@require_GET
def report_page(request: HttpRequest, key: str) -> HttpResponse:
    person = _person(request)
    report, filters, error = _load(request, key)
    tables: list[base.Table] = []
    if filters is not None:
        try:
            tables = report.build(person, filters)
        except base.ReportError as exc:
            error = str(exc)
    fmt = request.GET.get("format", "")
    if fmt in ("xlsx", "pdf") and filters is not None and not error:
        from reports import export

        log_event_atomic(person, "report.exported", {"report": key, "format": fmt})
        if fmt == "xlsx":
            resp = HttpResponse(export.to_xlsx(report, tables, filters), content_type=XLSX)
        else:
            resp = HttpResponse(
                export.to_pdf(report, tables, filters, person), content_type="application/pdf"
            )
        resp["Content-Disposition"] = f'attachment; filename="report_{key}.{fmt}"'
        return resp
    return render(
        request,
        "reports/report.html",
        {
            "report": report,
            "tables": tables,
            "error": error,
            "f": request.GET,
            "query": filters.query() if filters else "",
            "units": _units(),
            "kinds": report.kinds() if report.kinds else [],
            "people": _people_in_scope(person) if key == "person" else [],
            "frequencies": schedules.FREQUENCIES,
            "deliveries": schedules.DELIVERIES,
            **_base(person),
        },
    )


def log_event_atomic(person: Person, action: str, after: dict[str, Any]) -> None:
    from django.db import transaction

    with transaction.atomic(), system_context():
        log_event(
            action, actor=person, object_type="reports.report", object_id=after.get("report", ""), after=after
        )


@require_login
@require_GET
def drill(request: HttpRequest, key: str) -> HttpResponse:
    person = _person(request)
    report, filters, error = _load(request, key)
    records: list[base.Record] = []
    if filters is not None and report.drill is not None:
        records = report.drill(person, filters, request.GET.get("metric", ""), request.GET.get("group", ""))
    return render(
        request,
        "reports/drill.html",
        {
            "report": report,
            "records": records,
            "error": error,
            "back": filters.query() if filters else "",
            **_base(person),
        },
    )


# --- schedules -----------------------------------------------------------------------------------


@require_login
@require_http_methods(["GET", "POST"])
def schedule_list(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    if request.method == "POST":
        try:
            schedules.create(
                person,
                request.POST.get("report", ""),
                request.POST.get("frequency", ""),
                request.POST.get("delivery", ""),
                request.POST,
                email=request.POST.get("email", "").strip(),
            )
            flash.success(request, "گزارش زمان‌بندی شد.")
        except base.ReportError as exc:
            flash.error(request, str(exc))
        return redirect("report_schedules")
    rows = schedules.mine(person)
    titles = {r.key: r.title for r in base.REPORTS.values()}
    return render(
        request,
        "reports/schedules.html",
        {
            "rows": [{"row": r, "title": titles.get(r.report_key, r.report_key)} for r in rows],
            "frequencies": dict(schedules.FREQUENCIES),
            "deliveries": dict(schedules.DELIVERIES),
            **_base(person),
        },
    )


@require_login
@require_POST
def schedule_stop(request: HttpRequest, schedule_id: int) -> HttpResponse:
    try:
        schedules.stop(_person(request), schedule_id)
        flash.success(request, "ارسال این گزارش متوقف شد.")
    except base.ReportError as exc:
        flash.error(request, str(exc))
    return redirect("report_schedules")


@require_login
@require_GET
def schedule_open(request: HttpRequest, schedule_id: int) -> HttpResponse:
    person = _person(request)
    with system_context():
        row = ReportSchedule.objects.filter(pk=schedule_id, owner=person).first()
    if row is None:
        return _not_found(request)
    query = base.Filters.parse(schedules.window_filter(row, timezone.now())).query()
    return redirect(f"/reports/{row.report_key}/?{query}")


# --- archive, timeline, my history ---------------------------------------------------------------


@require_login
@require_GET
def archive_page(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    query = archive.ArchiveQuery.parse(request.GET)
    rows: list[Any] = []
    error = ""
    searched = any(request.GET.get(k) for k in ("q", "who", "status", "from", "to", "secret"))
    if searched:
        try:
            rows = archive.search(person, query, base.Filters.parse(request.GET))
        except ValueError as exc:
            error = str(exc)
    return render(
        request,
        "reports/archive.html",
        {
            "rows": rows,
            "q": query,
            "f": request.GET,
            "statuses": archive.STATUSES,
            "error": error,
            "searched": searched,
            **_base(person),
        },
    )


@require_login
@require_GET
def timeline_page(request: HttpRequest, kind: str, object_id: int) -> HttpResponse:
    person = _person(request)
    line = timeline.build(person, kind, object_id)
    if line is None:
        return _not_found(request)
    return render(
        request,
        "reports/timeline.html",
        {"line": line, "kind_label": timeline.SOURCES[kind].label, **_base(person)},
    )


@require_login
@require_GET
def my_history(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    error = ""
    tables: list[base.Table] = []
    try:
        filters = base.Filters.parse(request.GET)
        filters.person_id = person.pk
        tables = catalog.history_tables(person, filters)
    except ValueError as exc:
        error = str(exc)
    return render(
        request,
        "reports/my_history.html",
        {"tables": tables, "error": error, "f": request.GET, "explain": WHAT_IS_RECORDED, **_base(person)},
    )


@require_login
@require_GET
def my_viewers(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    from chat.services import directory

    rows = viewers_of(person)
    names = directory(r.viewer_id for r in rows)
    items = [
        {
            "at": r.at,
            "who": names[r.viewer_id].full_name if r.viewer_id in names else "",
            "what": "سابقه شما" if r.target_type == "person.history" else "یکی از فرم‌های شما",
            "url": f"/forms/s/{r.target_id}/" if r.target_type == "forms.submission" else "",
        }
        for r in rows
    ]
    return render(request, "reports/my_viewers.html", {"items": items, **_base(person)})
