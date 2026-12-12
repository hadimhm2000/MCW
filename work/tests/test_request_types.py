"""Step 2.1: request types, home buttons, starter pack, import/export and the new tables' RLS."""

from __future__ import annotations

import pytest
from django.conf import settings
from django.db import connection, transaction

from core.configio import apply_config, export_config, load_starter_pack, read_pack
from core.models import ActivityEvent
from org.models import Position, Unit
from work import request_types as svc
from work.models import Request, RequestType

pytestmark = pytest.mark.django_db

CSV = (
    "code,title_fa,icon,responding_unit_fa,default_priority,needs_approval,"
    "due_normal_hours,due_important_hours,due_urgent_hours,note\n"
    "repair,درخواست تعمیر,wrench,نگهداری,normal,yes,24,8,2,\n"
    "incident_hazard,گزارش حادثه یا خطر,shield-alert,,urgent,no,2,1,0.5,\n"
)


@pytest.fixture
def maintenance(org_tree):
    return Unit.objects.create(name="نگهداری", parent=org_tree["unit"])


def _clean(**extra):
    data = {"code": "repair", "name": "درخواست تعمیر", "icon": "wrench", "due_urgent": "2"}
    data.update(extra)
    clean, errors = svc.clean_type(data)
    assert errors == []
    return clean


def test_fresh_install_has_no_types_and_admin_sees_empty_state(client, login_as, admin_person):
    assert RequestType.objects.count() == 0
    response = login_as(admin_person).get("/admin/request-types/")
    assert response.status_code == 200
    assert "هنوز هیچ نوع درخواستی تعریف نشده است" in response.content.decode()


def test_admin_pages_need_permission(client, login_as, org_tree, make_person):
    worker = make_person()
    org_tree["worker_a"].assignments.create(person=worker)
    c = login_as(worker)
    for url in ("/admin/request-types/", "/admin/request-types/new/", "/admin/home-buttons/"):
        assert c.get(url).status_code == 403


def test_create_edit_disable_reorder_are_audited(admin_person, maintenance):
    with transaction.atomic():
        repair = svc.save_type(actor=admin_person, clean=_clean(responder_unit_id=maintenance.pk))
        it = svc.save_type(actor=admin_person, clean=_clean(code="it_issue", name="مشکل IT", icon="monitor"))
    assert repair.responder_unit == maintenance and repair.due_hours == {"urgent": 2.0}
    assert [t.code for t in RequestType.objects.order_by("sort_order")] == ["repair", "it_issue"]
    with transaction.atomic():
        svc.save_type(actor=admin_person, clean=_clean(name="تعمیرات"), rtype=repair)
        svc.move(actor=admin_person, rtype=it, direction=-1)
        svc.set_active(actor=admin_person, rtype=repair, active=False)
    assert [t.code for t in RequestType.objects.order_by("sort_order")] == ["it_issue", "repair"]
    repair.refresh_from_db()
    assert repair.name == "تعمیرات" and repair.status == "inactive"
    actions = set(ActivityEvent.objects.values_list("action", flat=True))
    assert {
        "request_type.created",
        "request_type.updated",
        "request_type.reordered",
        "request_type.disabled",
    } <= actions
    with pytest.raises(svc.RequestTypeError), transaction.atomic():
        svc.save_type(actor=admin_person, clean=_clean(), rtype=it)  # duplicate code


def test_bad_values_are_rejected():
    _, errors = svc.clean_type({"code": "Repair!", "name": "", "due_urgent": "abc", "default_priority": "x"})
    assert len(errors) >= 4


def test_import_preview_applies_nothing_then_apply(admin_person, maintenance):
    rows = svc.read_file("types.csv", ("﻿" + CSV).encode("utf-8"))
    preview = svc.preview_import(rows)
    assert preview.ok and preview.counts == {"new": 2, "changed": 0, "same": 0, "error": 0}
    assert RequestType.objects.count() == 0
    svc.apply_import(actor=admin_person, rows=rows)
    incident = RequestType.objects.get(code="incident_hazard")
    assert incident.needs_supervisor_approval is False and incident.button_style == "danger"
    assert incident.due_hours["urgent"] == 0.5
    assert RequestType.objects.get(code="repair").responder_unit == maintenance
    again = svc.preview_import(rows)
    assert again.counts["same"] == 2


def test_import_with_errors_changes_nothing(admin_person, maintenance):
    bad = CSV + "repair,دوباره,wrench,واحد ناموجود,normal,maybe,24,8,2,\n"
    rows = svc.read_file("types.csv", bad.encode("utf-8"))
    preview = svc.preview_import(rows)
    assert not preview.ok
    errors = " ".join(" ".join(r.errors) for r in preview.rows)
    assert "تکرار" in errors and "پیدا نشد" in errors and "بله یا خیر" in errors
    with pytest.raises(svc.RequestTypeError):
        svc.apply_import(actor=admin_person, rows=rows)
    assert RequestType.objects.count() == 0


def test_export_round_trip_csv_and_xlsx(admin_person, maintenance):
    svc.apply_import(actor=admin_person, rows=svc.read_file("t.csv", CSV.encode()))
    rows = svc.export_rows()
    for name, data in (("t.csv", svc.rows_to_csv(rows)), ("t.xlsx", svc.rows_to_xlsx(rows))):
        preview = svc.preview_import(svc.read_file(name, data))
        assert preview.counts["same"] == 2, (name, preview.rows)


def test_import_via_ui(client, login_as, admin_person, maintenance):
    from django.core.files.uploadedfile import SimpleUploadedFile

    c = login_as(admin_person)
    response = c.post("/admin/request-types/import/", {"file": SimpleUploadedFile("t.csv", CSV.encode())})
    assert "پیش‌نمایش" in response.content.decode() and RequestType.objects.count() == 0
    c.post("/admin/request-types/import/", {"action": "apply"})
    assert RequestType.objects.count() == 2


def test_tile_starter_pack_loads_types_and_buttons(admin_person):
    load_starter_pack("tile_factory", actor=admin_person, apply=True)
    codes = list(RequestType.objects.order_by("sort_order").values_list("code", flat=True))
    assert codes == [
        "repair",
        "breakdown",
        "cleaning_services",
        "it_issue",
        "incident_hazard",
        "other_request",
    ]
    repair = RequestType.objects.get(code="repair")
    assert repair.responder_unit is not None and repair.responder_unit.name == "نگهداری و تعمیرات"
    operator = Position.objects.get(title="اپراتور پرس")
    assert [t.code for t in svc.buttons_for(operator)] == codes
    load_starter_pack("tile_factory", actor=admin_person, apply=True)  # idempotent
    assert RequestType.objects.count() == 6


def test_config_round_trip_includes_request_types(admin_person, maintenance):
    svc.apply_import(actor=admin_person, rows=svc.read_file("t.csv", CSV.encode()))
    data = export_config()
    assert {t["code"] for t in data["request_types"]} == {"repair", "incident_hazard"}
    pack = read_pack("tile_factory")
    pack["positions"][1]["home_buttons"] = ["no_such_type"]
    with pytest.raises(Exception, match="no_such_type"):
        apply_config(pack, actor=admin_person)


def test_home_buttons_limit_unknown_and_copy(admin_person, org_tree):
    svc.apply_import(actor=admin_person, rows=svc.read_file("t.csv", CSV.replace("نگهداری", "").encode()))
    source, target = org_tree["worker_a"], org_tree["worker_b"]
    with transaction.atomic():
        svc.set_buttons(
            actor=admin_person, position=source, codes=["incident_hazard", "repair", "repair", ""]
        )
    assert source.home_buttons == ["incident_hazard", "repair"]
    with pytest.raises(svc.RequestTypeError):
        svc.clean_buttons(["repair"] * 1 + [f"x{i}" for i in range(6)])
    with pytest.raises(svc.RequestTypeError):
        svc.clean_buttons(["nope"])
    with transaction.atomic():
        assert svc.copy_buttons(actor=admin_person, source=source, targets=[target, source]) == 1
    target.refresh_from_db()
    assert target.home_buttons == ["incident_hazard", "repair"]
    assert ActivityEvent.objects.filter(action="position.home_buttons").count() == 2


def test_home_buttons_ui(client, login_as, admin_person, org_tree):
    svc.apply_import(actor=admin_person, rows=svc.read_file("t.csv", CSV.replace("نگهداری", "").encode()))
    c = login_as(admin_person)
    pos = org_tree["worker_a"]
    assert c.get("/admin/home-buttons/").status_code == 200
    c.post(f"/admin/home-buttons/{pos.pk}/", {"slot0": "repair", "slot1": "incident_hazard"})
    pos.refresh_from_db()
    assert pos.home_buttons == ["repair", "incident_hazard"]
    c.post(f"/admin/home-buttons/{pos.pk}/copy/", {"targets": [org_tree["worker_b"].pk]})
    assert Position.objects.get(pk=org_tree["worker_b"].pk).home_buttons == ["repair", "incident_hazard"]


def test_requests_are_protected_by_rls(org_tree, make_person, admin_person):
    """A worker cannot read another worker's request with raw SQL through the app role."""
    rtype = svc.save_type(actor=admin_person, clean=_clean())
    a, b = make_person(), make_person()
    org_tree["worker_a"].assignments.create(person=a)
    org_tree["worker_b"].assignments.create(person=b)
    mine = Request.objects.create(type=rtype, requester=a)
    Request.objects.create(type=rtype, requester=b)
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f'SET LOCAL ROLE "{settings.DB_APP_ROLE}"')
        cur.execute("SELECT set_config('app.person_id', %s, true)", [str(a.pk)])
        cur.execute("SELECT id FROM requests")
        assert [r[0] for r in cur.fetchall()] == [mine.pk]
        cur.execute("SELECT count(*) FROM tasks")
        assert cur.fetchone()[0] == 0
