"""Step 1.10: HR import, REST adapter, bulk assignment with undo, profile and Persian search."""

from __future__ import annotations

import io
import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from django.utils import timezone

from core.configio import load_starter_pack
from core.crypto import decrypt
from core.models import ActivityEvent
from core.rls import system_context
from identity import bulk, hr_api, hr_import
from identity.models import BulkKind, BulkOperation, HrApiSource, ImportJob, Person
from identity.people import search_people
from org.models import PersonPosition, Shift

pytestmark = pytest.mark.django_db

DIRTY_CSV = (
    "شماره پرسنلی,نام کوچک,فامیلی,موبایل,ملی,بخش,سمت,نوبت کاری,استخدام,وضعیت\n"
    "۱۰۰۱,علي,رضايي,۰۹۱۲۱۲۳۴۵۶۷,0012345678,مدیر نگهداری و تعمیرات,رئیس مکانیک,روزکار,1400/01/15,فعال\n"
    "1002, مریم ,کریمی,+989121112233,,رئیس پرس و خشک‌کن,سرپرست شیفت,شیفت ب,1402/06/01,active\n"
    "1003,,بی‌نام,0912,,,,,,\n"
    "1001,تکراری,دوباره,,,,,,,\n"
    "1004,سارا,احمدی,09125556677,12345,,,,,\n"
    "1005,حسن,موسوی,09124445566,,,پستی که نیست,,1399/13/40,\n"
    "1006,نگار,صادقی,09127778899,,مدیر تولید,سرپرست شیفت,شیفت ز,,\n"
    "1007,کاوه,نوری,09123334455,,مدیر تولید,اپراتور پرس,شیفت الف,,left\n"
).encode()
MAPPING = {
    "employee_code": "شماره پرسنلی",
    "first_name": "نام کوچک",
    "last_name": "فامیلی",
    "phone": "موبایل",
    "national_id": "ملی",
    "unit": "بخش",
    "post_title": "سمت",
    "shift": "نوبت کاری",
    "hire_date": "استخدام",
    "status": "وضعیت",
}


@pytest.fixture
def pack() -> None:
    assert load_starter_pack("tile_factory", actor=None, apply=True).ok


def _preview(content: bytes = DIRTY_CSV, deactivate: bool = False) -> ImportJob:
    _headers, rows = hr_import.read_table("hr.csv", content)
    with system_context():
        return hr_import.build_preview(
            actor=None, source="file", mapping=MAPPING, rows=rows, deactivate_missing=deactivate
        )


def test_dirty_file_preview_counts_and_applies_nothing(pack):
    job = _preview()
    s = job.stats
    assert (s["create"], s["duplicate"], s["error"]) == (3, 1, 4)
    errors = {r.raw["employee_code"]: r.error_text for r in job.rows.filter(action="error")}
    assert "نام" in errors["1003"] and "کد ملی" in errors["1004"]
    assert "تاریخ" in errors["1005"] and "شیفت" in errors["1006"]
    assert Person.objects.count() == 0  # preview only
    assert job.rows.get(action="duplicate").row_number == 5


def test_ambiguous_post_goes_to_no_post_list(pack):
    csv_text = "شماره پرسنلی,نام کوچک,فامیلی,سمت,بخش\n3001,الف,ب,سرپرست شیفت,مدیر تولید\n".encode()
    _h, rows = hr_import.read_table("x.csv", csv_text)
    mapping = {
        "employee_code": "شماره پرسنلی",
        "first_name": "نام کوچک",
        "last_name": "فامیلی",
        "post_title": "سمت",
        "unit": "بخش",
    }
    with system_context():
        job = hr_import.build_preview(
            actor=None, source="file", mapping=mapping, rows=rows, deactivate_missing=False
        )
        hr_import.apply_job(actor=None, job=job)
        assert job.stats["no_post"] == ["3001"]
        assert [p.employee_code for p in hr_import.people_without_post()] == ["3001"]


def test_apply_import_matches_posts_and_encrypts_national_id(pack):
    job = _preview()
    with system_context():
        result = hr_import.apply_job(actor=None, job=job)
    assert result["created"] == 3 and result["failed"] == 5
    ali = Person.objects.get(employee_code="1001")
    assert ali.first_name == "علي" and ali.phone == "09121234567"
    assert decrypt(ali.national_id_enc) == "0012345678"
    assert PersonPosition.objects.get(person=ali).position.title == "رئیس مکانیک"
    # "سرپرست شیفت" exists several times: the unit column picks the one under the press unit.
    maryam = Person.objects.get(employee_code="1002")
    post = PersonPosition.objects.get(person=maryam).position
    assert post.title == "سرپرست شیفت" and post.parent_position.title == "رئیس پرس و خشک‌کن"
    assert maryam.phone == "09121112233"
    assert maryam.shift is not None and maryam.shift.name == "شیفت ب"
    assert Person.objects.get(employee_code="1007").status == "inactive"
    dump = json.dumps(list(ActivityEvent.objects.values("before", "after")), ensure_ascii=False, default=str)
    assert "0012345678" not in dump
    assert ActivityEvent.objects.filter(action="hr.import_applied").exists()
    with pytest.raises(hr_import.HrImportError), system_context():
        hr_import.apply_job(actor=None, job=job)


def test_reimport_updates_and_deactivates_missing(pack):
    with system_context():
        hr_import.apply_job(actor=None, job=_preview())
    second = (
        "شماره پرسنلی,نام کوچک,فامیلی,موبایل,ملی,بخش,سمت,نوبت کاری,استخدام,وضعیت\n"
        "1001,علی,رضایی,09121234567,0012345678,مدیر نگهداری و تعمیرات,رئیس مکانیک,روزکار,1400/01/15,فعال\n"
    ).encode()
    job = _preview(second, deactivate=True)
    assert job.stats["update"] == 1 and set(job.stats["missing"]) == {"1002"}
    with system_context():
        result = hr_import.apply_job(actor=None, job=job)
    assert result == {"created": 0, "updated": 1, "deactivated": 1, "failed": 0}
    assert Person.objects.get(employee_code="1002").status == "inactive"
    assert Person.objects.get(employee_code="1001").first_name == "علی"


def test_manual_people_are_not_deactivated_by_sync(pack, make_person):
    manual = make_person()
    job = _preview(deactivate=True)
    assert manual.employee_code not in job.stats["missing"]


def test_guess_mapping_and_blank_template():
    headers = ["کد پرسنلی", "نام", "نام خانوادگی", "x"]
    assert hr_import.guess_mapping(headers) == {
        "employee_code": "کد پرسنلی",
        "first_name": "نام",
        "last_name": "نام خانوادگی",
    }
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(hr_import.blank_template_xlsx())).active
    assert ws is not None
    assert [c.value for c in ws[1]][:3] == ["کد پرسنلی", "نام", "نام خانوادگی"]


def test_rest_adapter_with_mock_server(pack):
    payload = {
        "data": {
            "items": [
                {
                    "code": "2001",
                    "fname": "زهرا",
                    "lname": "امینی",
                    "title": "انباردار قطعات",
                    "dept": "مدیر تأمین و زنجیره تأمین",
                },
                {"code": "2002", "fname": "", "lname": "بی‌نام"},
            ]
        }
    }
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(request.headers)
        return httpx.Response(200, json=payload)

    with system_context():
        source = HrApiSource(
            name="hr",
            url="https://hr.example.test/people",
            auth_header="X-Api-Key",
            records_path="data.items",
            mapping={
                "employee_code": "code",
                "first_name": "fname",
                "last_name": "lname",
                "post_title": "title",
                "unit": "dept",
            },
        )
        hr_api.set_api_key(source, "secret-key")
        source.save()
        assert b"secret-key" not in bytes(source.api_key_enc)
        job = hr_api.preview_from_api(
            actor=None, source=source, deactivate_missing=False, transport=httpx.MockTransport(handler)
        )
    assert seen_headers["x-api-key"] == "secret-key"
    assert job.source == "api" and job.stats["create"] == 1 and job.stats["error"] == 1
    with system_context():
        hr_import.apply_job(actor=None, job=job)
    assert PersonPosition.objects.get(person__employee_code="2001").position.title == "انباردار قطعات"

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(hr_api.HrApiError), system_context():
        hr_api.preview_from_api(
            actor=None, source=source, deactivate_missing=False, transport=httpx.MockTransport(broken)
        )


# --- bulk assignment --------------------------------------------------------------------------------


@pytest.fixture
def staff(org_tree, make_person) -> dict[str, Any]:
    people = {}
    for key in ("manager", "head_a", "head_b", "worker_a", "worker_b"):
        people[key] = make_person()
        PersonPosition.objects.create(person=people[key], position=org_tree[key])
    return people


def test_bulk_set_superior_preview_apply_undo(staff, admin_person):
    workers = [staff["worker_a"], staff["worker_b"]]
    preview = bulk.plan(BulkKind.SET_SUPERIOR, workers, staff["head_b"])
    assert len(preview.ok_items) == 2
    op = bulk.apply(actor=admin_person, preview=preview)
    assert PersonPosition.objects.get(person=staff["worker_a"]).reports_to_id == staff["head_b"].pk
    assert bulk.superior_of(staff["worker_a"]) == staff["head_b"]
    # Someone changes worker_b by hand: undo must not overwrite that.
    PersonPosition.objects.filter(person=staff["worker_b"]).update(reports_to=staff["manager"])
    result = bulk.undo(actor=admin_person, op=op)
    assert result == {"restored": 1, "conflicts": 1}
    assert PersonPosition.objects.get(person=staff["worker_a"]).reports_to_id is None
    with pytest.raises(bulk.BulkError):
        bulk.undo(actor=admin_person, op=op)
    assert ActivityEvent.objects.filter(action__in=("bulk.applied", "bulk.undone")).count() == 2


def test_bulk_undo_expires_after_setting(staff, admin_person):
    op = bulk.apply(
        actor=admin_person, preview=bulk.plan(BulkKind.SET_SUPERIOR, [staff["worker_a"]], staff["manager"])
    )
    assert op.undo_until is not None and op.applied_at is not None
    assert op.undo_until - op.applied_at == timedelta(hours=72)
    BulkOperation.objects.filter(pk=op.pk).update(undo_until=timezone.now() - timedelta(minutes=1))
    with pytest.raises(bulk.BulkError, match="مهلت"):
        bulk.undo(actor=admin_person, op=op)


def test_bulk_rejects_loops(staff):
    preview = bulk.plan(BulkKind.SET_SUPERIOR, [staff["manager"]], staff["worker_a"])
    assert preview.errors and "حلقه" in preview.errors[0].error
    preview = bulk.plan(BulkKind.SET_SUPERIOR, [staff["head_a"]], staff["head_a"])
    assert "حلقه" in preview.errors[0].error


def test_bulk_shift_and_move_unit_with_undo(staff, admin_person, org_tree):
    shift = Shift.objects.create(name="شیفت ج")
    op = bulk.apply(actor=admin_person, preview=bulk.plan(BulkKind.SET_SHIFT, [staff["worker_a"]], shift))
    assert Person.objects.get(pk=staff["worker_a"].pk).shift_id == shift.pk
    bulk.undo(actor=admin_person, op=op)
    assert Person.objects.get(pk=staff["worker_a"].pk).shift_id is None
    op = bulk.apply(
        actor=admin_person, preview=bulk.plan(BulkKind.MOVE_UNIT, [staff["worker_a"]], org_tree["worker_b"])
    )
    row = bulk.primary_row(staff["worker_a"])
    assert row is not None and row.position_id == org_tree["worker_b"].pk
    bulk.undo(actor=admin_person, op=op)
    row = bulk.primary_row(staff["worker_a"])
    assert row is not None and row.position_id == org_tree["worker_a"].pk


def test_bulk_excel_pairs(staff):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["کد فرد", "کد بالادست"])
    ws.append([staff["worker_a"].employee_code, staff["head_b"].employee_code])
    ws.append(["nope", staff["head_b"].employee_code])
    out = io.BytesIO()
    wb.save(out)
    preview = bulk.plan_from_rows(bulk.read_pairs("x.xlsx", out.getvalue()))
    assert len(preview.ok_items) == 1 and len(preview.errors) == 1


def test_bulk_pages(client, login_as, staff, admin_person):
    login_as(admin_person)
    r = client.post(
        "/people/bulk/",
        {"kind": "set_superior", "people": [staff["worker_a"].pk], "target": staff["head_b"].employee_code},
    )
    assert "۱ نفر" in r.content.decode()
    client.post("/people/bulk/apply/")
    assert PersonPosition.objects.get(person=staff["worker_a"]).reports_to_id == staff["head_b"].pk
    op = BulkOperation.objects.get()
    client.post(f"/people/bulk/{op.pk}/undo/")
    assert PersonPosition.objects.get(person=staff["worker_a"]).reports_to_id is None
    client.cookies.clear()
    login_as(staff["worker_a"])
    assert client.get("/people/bulk/").status_code == 403


# --- search and profile ----------------------------------------------------------------------------


def test_persian_search_variants(org_tree, make_person):
    p = make_person(first_name="علی‌رضا", last_name="كريمي", employee_code="5501")
    PersonPosition.objects.create(person=p, position=org_tree["head_a"])
    with system_context():
        for query in ("علیرضا", "علي رضا", "علی‌رضا", "کریمی", "كريمي", "5501", "۵۵۰۱", "رئيس الف", "رئیس‌الف"):
            assert [c.id for c in search_people(query)] == [p.pk], query
        assert search_people("ناشناس") == []


def test_profile_and_search_pages(client, login_as, org_tree, make_person):
    viewer = make_person()
    PersonPosition.objects.create(person=viewer, position=org_tree["worker_a"])
    other = make_person(first_name="مینا", last_name="شریفی", phone="09120001122", phone_visibility="chain")
    PersonPosition.objects.create(person=other, position=org_tree["worker_b"])
    login_as(viewer)
    page = client.get(f"/people/{other.pk}/").content.decode()
    assert "مینا شریفی" in page and "اپراتور ب" in page
    assert "۰۹۱۲۰۰۰۱۱۲۲" not in page  # chain-only phone is hidden from people outside the chain
    assert "مینا" in client.get("/people/search/?q=شريفي").content.decode()
    assert client.get("/me/").status_code == 200


def test_import_requires_admin_and_second_factor(client, login_as, admin_person, make_person, org_tree):
    login_as(admin_person)
    r = client.get("/people/import/")
    assert r.status_code == 302 and r["Location"].startswith("/security/verify/")
    client.cookies.clear()
    login_as(admin_person, mfa_at=timezone.now())
    assert client.get("/people/import/").status_code == 200
    upload = io.BytesIO("کد پرسنلی,نام,نام خانوادگی\n7001,رضا,امیری\n".encode())
    upload.name = "people.csv"
    client.post("/people/import/", {"file": upload})
    assert client.get("/people/import/map/").status_code == 200
    r = client.post(
        "/people/import/map/",
        {
            "map_employee_code": "کد پرسنلی",
            "map_first_name": "نام",
            "map_last_name": "نام خانوادگی",
            "profile_name": "اکسل ما",
        },
    )
    job = ImportJob.objects.latest("id")
    assert r["Location"] == f"/people/import/{job.pk}/"
    assert not Person.objects.filter(employee_code="7001").exists()
    client.post(f"/people/import/{job.pk}/", {"action": "apply"})
    assert Person.objects.filter(employee_code="7001").exists()
    worker = make_person()
    PersonPosition.objects.create(person=worker, position=org_tree["worker_a"])
    client.cookies.clear()
    login_as(worker, mfa_at=timezone.now())
    assert client.get("/people/import/").status_code == 403


def test_manual_add(client, login_as, admin_person, org_tree):
    login_as(admin_person, mfa_at=timezone.now())
    r = client.post(
        "/people/add/",
        {
            "employee_code": "8001",
            "first_name": "یاسر",
            "last_name": "ملکی",
            "phone": "09121231234",
            "post": org_tree["worker_a"].pk,
        },
    )
    assert r.status_code == 302
    assert PersonPosition.objects.get(person__employee_code="8001").position == org_tree["worker_a"]
    r = client.post("/people/add/", {"employee_code": "8001", "first_name": "x", "last_name": "y"})
    assert "قبلاً ثبت شده" in r.content.decode()


def test_search_ranks_partial_and_near_matches(org_tree, make_person):
    ali = make_person(first_name="علی", last_name="احمدی", employee_code="7001")
    alireza = make_person(first_name="علیرضا", last_name="نوری", employee_code="7002")
    hosein = make_person(first_name="حسین", last_name="بوعلی", employee_code="7003")
    gholam = make_person(first_name="غلامرضا", last_name="رستمی", employee_code="7004")
    make_person(first_name="مینا", last_name="شریفی", employee_code="7005")
    for p in (ali, alireza, hosein, gholam):
        PersonPosition.objects.create(person=p, position=org_tree["worker_a"])
    with system_context():
        found = search_people("عل")
        assert [c.id for c in found] == [ali.pk, alireza.pk, hosein.pk, gholam.pk]
        assert [c.rank for c in found] == [1, 1, 3, 5]
        assert [c.id for c in search_people("علی")][:1] == [ali.pk]  # the exact name comes first
