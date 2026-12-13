"""Step 3.11: archive, timelines, reports, exports, schedules, «سابقه من»."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.utils import timezone
from openpyxl import load_workbook

from core.models import Notification, RecordView, ReportSchedule
from core.rls import rls_context
from forms.tests.conftest import forms_world  # noqa: F401
from forms.tests.test_submissions import filled, fw, send  # noqa: F401
from letters.tests.test_letters import lw, sent  # noqa: F401
from org.access import clear_cache
from org.models import Permission, PersonPermissionOverride
from reports import base, schedules, timeline
from work import flow
from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


def grant(person: Any, code: str) -> None:
    PersonPermissionOverride.objects.create(
        person=person, permission=Permission.objects.get(key=code), effect="grant", reason="test"
    )
    clear_cache(person)


def submit(w: dict[str, Any], key: str = "worker") -> Any:
    return flow.submit(w[key], flow.NewRequest(rtype=w["repair"]))


def keys(person: Any) -> set[str]:
    return {r.key for r in base.available(person)}


# --- visibility per template ---------------------------------------------------------------------


def test_reports_follow_the_permission_templates(lw: dict[str, Any], admin_person: Any) -> None:  # noqa: F811
    w = lw
    assert keys(w["worker"]) == {"person"}  # executive: only their own history
    assert keys(w["sup"]) == {
        "person",
        "requests",
        "response",
        "handover",
    }  # supervisor: unit reports (owner's decision)
    assert keys(w["mhead"]) == {"person", "requests", "response", "handover"}  # head: «دیدن گزارش واحد»
    assert keys(w["mgr"]) >= {"requests", "forms_letters"} and "activity" not in keys(w["mgr"])
    assert keys(w["sec"]) == {"person", "forms_letters"}  # secretariat: letter archive
    assert "activity" in keys(admin_person)  # «گزارش ممیزی» is the admin's


def test_request_report_counts_only_what_the_viewer_may_see(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    mine = submit(w, "worker")
    other = submit(w, "worker_b")  # another branch
    rows = base.REPORTS["requests"].build(w["sup"], base.Filters())
    by_type = {r[0].value: r[-1].value for r in rows[0].rows}
    assert by_type == {"درخواست تعمیر": 1}  # sup sees only their own branch
    total = {
        r[0].value: r[-1].value for r in base.REPORTS["requests"].build(w["mgr"], base.Filters())[0].rows
    }
    assert total == {"درخواست تعمیر": 2}
    # every number links to the records behind it
    cell = rows[0].rows[0][-1]
    assert cell.href.startswith("/reports/requests/list/")
    page = login_as(w["mhead"]).get("/reports/requests/").content.decode()
    assert "وضعیت درخواست‌ها" in page
    assert login_as(w["worker"]).get("/reports/requests/").status_code == 403
    drill = base.REPORTS["requests"].drill
    assert drill is not None
    recs = drill(w["sup"], base.Filters(), "all", "type:repair")
    assert [r.url for r in recs] == [f"/requests/{mine.pk}/"]
    assert f"/requests/{other.pk}/" in {
        r.url for r in drill(w["mgr"], base.Filters(), "pending", "type:repair")
    }


def test_jalali_filters_and_bad_dates(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    submit(w)
    import jdatetime

    today = jdatetime.date.today().strftime("%Y/%m/%d")
    tomorrow = (jdatetime.date.today() + timedelta(days=1)).strftime("%Y/%m/%d")
    f = base.Filters.parse({"from": today, "to": today})
    assert base.REPORTS["requests"].build(w["mgr"], f)[0].rows
    assert not base.REPORTS["requests"].build(w["mgr"], base.Filters.parse({"from": tomorrow}))[0].rows
    with pytest.raises(ValueError):
        base.Filters.parse({"from": "1405/13/40"})
    page = login_as(w["mgr"]).get("/reports/requests/?from=xx").content.decode()
    assert "تاریخ را به شکل" in page


# --- exports -------------------------------------------------------------------------------------


def test_excel_and_pdf_exports(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    submit(w)
    client = login_as(w["mgr"])
    resp = client.get("/reports/requests/?format=xlsx")
    assert resp.status_code == 200 and "spreadsheet" in resp["Content-Type"]
    ws = load_workbook(io.BytesIO(resp.content)).worksheets[0]
    values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
    assert "وضعیت درخواست‌ها" in values and "درخواست تعمیر" in values and 1 in values
    html = __import__("reports.export", fromlist=["to_html"]).to_html(
        base.REPORTS["requests"],
        base.REPORTS["requests"].build(w["mgr"], base.Filters()),
        base.Filters(),
        w["mgr"],
    )
    assert "درخواست تعمیر" in html and 'dir="rtl"' in html
    pdf = client.get("/reports/requests/?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


# --- person history, record_views ------------------------------------------------------------------


def test_person_history_needs_the_sensitive_permission(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    report = base.REPORTS["person"]
    assert report.build(w["worker"], base.Filters())  # everyone sees their own
    with pytest.raises(base.ReportError):  # off in every template, even for the manager
        report.build(w["mgr"], base.Filters(person_id=w["worker"].pk))
    grant(w["mgr"], "memo.view_person")
    with pytest.raises(base.ReportError):  # outside the chain: worker_b is not under mhead
        grant(w["mhead"], "memo.view_person")
        report.build(w["mhead"], base.Filters(person_id=w["worker"].pk))
    assert not RecordView.objects.exists()
    report.build(w["mgr"], base.Filters(person_id=w["worker"].pk))
    view = RecordView.objects.get()
    assert (view.viewer_id, view.target_type, view.target_id) == (
        w["mgr"].pk,
        "person.history",
        str(w["worker"].pk),
    )
    page = login_as(w["worker"]).get("/me/history/viewers/").content.decode()
    assert w["mgr"].full_name in page and "سابقه شما" in page
    mine = login_as(w["worker"]).get("/me/history/").content.decode()
    assert "چه چیزی ثبت می‌شود" in mine and "کارهای انجام‌شده" in mine


def test_archive_search_and_views_are_recorded(fw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = fw
    sub = send(w, filled(w))
    client = login_as(w["sup"])
    page = client.get("/archive/?q=" + sub.form_version.form.title[:4]).content.decode()
    assert f"/forms/s/{sub.pk}/" in page
    assert client.get(f"/forms/s/{sub.pk}/").status_code == 200
    assert login_as(w["worker_b"]).get("/archive/?status=signed").content.decode().count("/forms/s/") == 0
    assert RecordView.objects.filter(
        viewer=w["sup"], target_type="forms.submission", target_id=str(sub.pk)
    ).exists()
    login_as(w["worker"]).get(f"/forms/s/{sub.pk}/")  # the filler opening their own form is not a «view»
    assert not RecordView.objects.filter(viewer=w["worker"]).exists()
    viewers = login_as(w["worker"]).get("/me/history/viewers/").content.decode()
    assert "یکی از فرم‌های شما" in viewers


# --- timelines -------------------------------------------------------------------------------------


def test_request_timeline_shows_waiting_times(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    req = submit(w)
    with rls_context(w["sup"].pk):
        flow.approve(w["sup"], req)
    line = timeline.build(w["worker"], "request", req.pk, now=timezone.now() + timedelta(hours=3))
    assert line is not None
    assert [s.label for s in line.steps][:2] == ["ثبت شد", "تأیید سرپرست"]
    assert line.steps[0].waited is None and line.steps[1].waited is not None
    assert not line.finished and line.waiting_for is not None and line.waiting_for >= timedelta(hours=2)
    assert timeline.build(w["worker_b"], "request", req.pk) is None  # no access, no timeline
    page = login_as(w["worker"]).get(f"/timeline/request/{req.pk}/").content.decode()
    assert "تأیید سرپرست" in page and "در انتظار" in page
    assert login_as(w["worker_b"]).get(f"/timeline/request/{req.pk}/").status_code == 404
    assert login_as(w["worker"]).get(f"/timeline/nothing/{req.pk}/").status_code == 404


def test_letter_timeline_follows_letter_visibility(lw: dict[str, Any]) -> None:  # noqa: F811
    w = lw
    letter = sent(w, ["worker"])
    assert [s.label for s in timeline.steps_for(w["worker"], "letter", letter.pk)] == ["امضا و ارسال شد"]
    assert timeline.build(w["worker2"], "letter", letter.pk) is None


# --- schedules -------------------------------------------------------------------------------------


def test_scheduled_reports_notify_without_content_and_email(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    submit(w)
    with pytest.raises(base.ReportError):
        schedules.create(w["worker"], "requests", "weekly", "notify", {})
    weekly = schedules.create(w["mgr"], "requests", "weekly", "notify", {"kind": "repair"})
    schedules.create(w["mgr"], "requests", "monthly", "email", {}, email="boss@example.com")
    with pytest.raises(base.ReportError):
        schedules.create(w["mgr"], "requests", "monthly", "email", {}, email="not-an-address")
    now = timezone.now()
    assert schedules.send_due(now) == 2
    assert schedules.send_due(now + timedelta(days=1)) == 0  # not due again yet
    assert schedules.send_due(now + timedelta(days=7)) == 1  # the weekly one
    notes = Notification.objects.filter(person=w["mgr"], kind="report.ready")
    assert notes.count() == 3 and all("تعمیر" not in n.title for n in notes)
    assert len(mail.outbox) == 1 and mail.outbox[0].attachments[0][0] == "report_requests.xlsx"
    opened = login_as(w["mgr"]).get(f"/reports/schedules/{weekly.pk}/open/")
    assert opened.status_code == 302 and "kind=repair" in opened["Location"] and "from=" in opened["Location"]
    assert login_as(w["mhead"]).get(f"/reports/schedules/{weekly.pk}/open/").status_code == 404
    schedules.stop(w["mgr"], weekly.pk)
    assert not ReportSchedule.objects.get(pk=weekly.pk).active
    assert schedules.send_due(now + timedelta(days=60)) == 1  # only the monthly one is left


def test_activity_report_for_audit_holders(lw: dict[str, Any], admin_person: Any) -> None:  # noqa: F811
    w = lw
    rows = base.REPORTS["activity"].build(admin_person, base.Filters())[0].rows
    assert [r[0].value for r in rows] == ["ورودها", "تغییرات ساختار", "چاپ‌ها"]
    assert base.get(w["mgr"], "activity") is None


def test_pages_render(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    submit(w)
    client = login_as(w["mgr"])
    index = client.get("/reports/").content.decode()
    assert "وضعیت درخواست‌ها" in index and "فعالیت سیستم" not in index
    assert (
        "درخواست تعمیر" in client.get("/reports/requests/list/?metric=all&group=type:repair").content.decode()
    )
    assert client.get("/reports/schedules/").status_code == 200
    assert client.get("/reports/handover/").status_code == 200
    assert client.get("/reports/forms_letters/").status_code == 200
    assert client.get("/archive/?secret=1").status_code == 200
    assert client.get("/reports/activity/").status_code == 403


def test_pilot_kpis(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    submit(w)
    assert base.get(w["worker"], "kpis") is None and base.get(w["mgr"], "kpis") is not None
    rows = {r[1].value: r[2].value for r in base.REPORTS["kpis"].build(w["mgr"], base.Filters())[0].rows}
    assert rows["تعداد درخواست‌ها"] == 1 and rows["فرم‌های دیجیتال فعال"] == 0
    assert "شاخص‌های پایلوت" in login_as(w["mgr"]).get("/reports/kpis/").content.decode()
