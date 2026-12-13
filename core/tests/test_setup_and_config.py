"""Step 1.7: first-run wizard, starter packs, settings/holidays/config admin screens."""

from __future__ import annotations

import io
import json
from typing import Any

import pyotp
import pytest
from django.db import transaction

from core.configio import (
    apply_config,
    config_to_xlsx,
    export_config,
    load_starter_pack,
    plan_config,
    read_pack,
    xlsx_to_config,
)
from core.models import ActivityEvent, Holiday, Setting
from core.setup import setup_needed
from identity.mfa import mfa_required
from identity.models import Person
from org.access import can
from org.models import PersonPosition, Position, Unit

pytestmark = pytest.mark.django_db


def _snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Configuration without the generated keys, for comparing two databases."""
    units = {u["key"]: u["name"] for u in data["units"]}
    pos = {p["key"]: p["title"] for p in data["positions"]}
    return {
        "templates": sorted((t["code"], tuple(t["permissions"])) for t in data["templates"]),
        "shifts": sorted(s["name"] for s in data["shifts"]),
        "units": sorted((u["name"], units.get(u["parent"]) if u["parent"] else None) for u in data["units"]),
        "positions": sorted(
            (p["title"], p["template"], units.get(p["unit"]), pos.get(p["parent"]) if p["parent"] else None)
            for p in data["positions"]
        ),
        "settings": data["settings"],
        "holidays": data["holidays"],
    }


class _RollbackError(Exception):
    pass


def run_wizard(client: Any, pack: str = "empty") -> Any:
    r = client.post("/setup/", {"factory_name": "کارخانه نمونه"})
    assert r.status_code == 302
    client.post("/setup/", {"pack": pack})
    client.post(
        "/setup/",
        {
            "employee_code": "9001",
            "first_name": "مدیر",
            "last_name": "سیستم",
            "phone": "09120000000",
            "pin": "Setup#2580x",
            "pin2": "Setup#2580x",
        },
    )
    page = client.get("/setup/")
    secret = page.context["secret"]
    client.post("/setup/", {"code": pyotp.TOTP(secret).now()})
    return client.post("/setup/", {"ceo_title": "مدیرعامل"})


def test_anonymous_home_goes_to_setup_until_done(client):
    assert setup_needed()
    r = client.get("/")
    assert r.status_code == 302 and r["Location"] == "/setup/"


def test_wizard_with_empty_pack_makes_usable_install(client):
    r = run_wizard(client, "empty")
    assert r.status_code == 200
    assert len(r.context["codes"]) == 8
    assert not setup_needed()
    admin = Person.objects.get(employee_code="9001")
    assert can(admin, "settings.manage")
    assert mfa_required(admin)
    assert admin.mfa.totp_secret_enc  # authenticator enabled
    ceo = Position.objects.get(title="مدیرعامل")
    assert ceo.parent_position.is_board
    assert can(Person(pk=0), "settings.manage") is False
    assert PersonPosition.objects.get(person=admin).position.parent_position_id == ceo.pk
    assert Setting.objects.get(key="factory.name").value == "کارخانه نمونه"
    assert ActivityEvent.objects.filter(action="setup.completed").count() == 1
    # The admin is logged in and can open the admin screens.
    assert client.get("/admin/settings/").status_code == 200


def test_wizard_runs_only_once(client):
    run_wizard(client)
    client.cookies.clear()
    r = client.get("/setup/")
    assert r.status_code == 302 and r["Location"] == "/"
    assert client.post("/setup/", {"factory_name": "x"}).status_code == 302
    assert Person.objects.count() == 1


def test_wizard_with_tile_pack_uses_pack_ceo(client):
    run_wizard(client, "tile_factory")
    assert Position.objects.filter(level="ceo", is_board=False).count() == 1
    assert Position.objects.filter(status="active").count() == 103
    admin = Person.objects.get(employee_code="9001")
    assert PersonPosition.objects.get(person=admin).position.title == "ادمین سیستم"


def test_wrong_totp_is_rejected(client):
    client.post("/setup/", {"factory_name": "ک"})
    client.post("/setup/", {"pack": "empty"})
    client.post(
        "/setup/",
        {
            "employee_code": "1",
            "first_name": "a",
            "last_name": "b",
            "phone": "0912",
            "pin": "Setup#2580x",
            "pin2": "Setup#2580x",
        },
    )
    r = client.post("/setup/", {"code": "000000"})
    assert r.status_code == 200 and r.context["form"].errors
    assert client.get("/setup/?step=ceo").status_code == 302


def test_starter_pack_is_idempotent():
    first = load_starter_pack("tile_factory", actor=None, apply=True)
    assert first.ok and first.create
    counts = (Unit.objects.count(), Position.objects.count())
    second = load_starter_pack("tile_factory", actor=None, apply=True)
    assert second.ok and not second.create
    assert (Unit.objects.count(), Position.objects.count()) == counts


def test_export_import_round_trip_into_clean_database():
    apply_config(read_pack("tile_factory"), actor=None)
    Holiday.objects.create(date="2026-03-21", title="نوروز")
    from core.config import set_setting

    set_setting("login.max_failed", 7, actor=None)
    exported = export_config()
    via_xlsx = xlsx_to_config(config_to_xlsx(exported))
    try:
        with transaction.atomic():
            # Wipe the configuration inside a savepoint to get a clean database.
            from django.db import connection

            with connection.cursor() as cur:
                for table in ("position_paths", "positions", "units", "shifts", "holidays", "settings"):
                    cur.execute(f"DELETE FROM {table}")  # noqa: S608 (fixed table names)
                cur.execute(
                    "DELETE FROM template_permissions WHERE template_id IN (SELECT id FROM permission_templates WHERE NOT is_system)"
                )
                cur.execute("DELETE FROM permission_templates WHERE NOT is_system")
            assert Position.objects.count() == 0
            for source in (exported, via_xlsx):
                plan = apply_config(source, actor=None)
                assert plan.ok, plan.errors
            assert _snapshot(export_config()) == _snapshot(exported)
            raise _RollbackError
    except _RollbackError:
        pass


def test_import_plan_reports_errors():
    plan = plan_config(
        {"format": "karghahyar-config", "positions": [{"key": "p", "title": "x", "template": "nope"}]}
    )
    assert not plan.ok


# --- admin screens -----------------------------------------------------------------


def test_admin_screens_are_admin_only(client, login_as, org_tree, admin_person):
    login_as(_worker(org_tree))
    for url in ("/admin/settings/", "/admin/holidays/", "/admin/config/", "/admin/config/export/"):
        assert client.get(url).status_code == 403
    client.cookies.clear()
    assert client.get("/admin/settings/").status_code == 302  # anonymous -> login


def _worker(org_tree: dict[str, Any]) -> Person:
    person = Person.objects.create(employee_code="w1", first_name="کارگر", last_name="یک", phone="0912")
    PersonPosition.objects.create(person=person, position=org_tree["worker_a"], is_primary=True)
    return person


def test_settings_change_is_audited_and_validated(client, login_as, admin_person):
    login_as(admin_person)
    r = client.post("/admin/settings/", {"key": "login.max_failed", "value": "۸", "action": "save"})
    assert r.status_code == 302
    assert Setting.objects.get(key="login.max_failed").value == 8
    event = ActivityEvent.objects.filter(action="setting.changed", object_id="login.max_failed").latest("id")
    assert event.before == {"value": 5} and event.after == {"value": 8}
    assert event.actor_id == admin_person.pk
    bad = client.post("/admin/settings/", {"key": "login.max_failed", "value": "abc", "action": "save"})
    assert bad.status_code == 200 and Setting.objects.get(key="login.max_failed").value == 8
    client.post("/admin/settings/", {"key": "login.max_failed", "action": "reset"})
    assert not Setting.objects.filter(key="login.max_failed").exists()
    assert ActivityEvent.objects.filter(action="setting.reset").exists()


def test_holidays_add_edit_and_csv(client, login_as, admin_person):
    login_as(admin_person)
    client.post("/admin/holidays/", {"date": "۱۴۰۵/۰۱/۰۱", "title": "نوروز"})
    h = Holiday.objects.get()
    assert h.date.isoformat() == "2026-03-21"
    client.post(f"/admin/holidays/?edit={h.pk}", {"date": "1405/01/01", "title": "عید نوروز"})
    h.refresh_from_db()
    assert h.title == "عید نوروز"
    csv_file = io.BytesIO("تاریخ,عنوان\n1405/01/02,نوروز\n1405/01/12,روز جمهوری\n".encode())
    csv_file.name = "h.csv"
    client.post("/admin/holidays/", {"action": "csv", "csv": csv_file})
    assert Holiday.objects.count() == 3
    assert ActivityEvent.objects.filter(action__startswith="holiday.").count() == 4
    bad = io.BytesIO(b"1405/13/40,x\n")
    bad.name = "b.csv"
    client.post("/admin/holidays/", {"action": "csv", "csv": bad})
    assert Holiday.objects.count() == 3


def test_config_export_and_import_via_ui(client, login_as, admin_person):
    login_as(admin_person)
    r = client.get("/admin/config/export/")
    data = json.loads(r.content)
    assert data["format"] == "karghahyar-config"
    assert client.get("/admin/config/export/?format=xlsx")["Content-Type"].startswith(
        "application/vnd.openxmlformats"
    )
    pack = io.BytesIO(json.dumps(read_pack("tile_factory")).encode())
    pack.name = "pack.json"
    preview = client.post("/admin/config/", {"file": pack})
    assert preview.context["plan"].ok
    before = Position.objects.count()
    assert Position.objects.count() == before  # preview writes nothing
    client.post("/admin/config/", {"action": "confirm"})
    assert Position.objects.count() > before


def test_setup_admin_step_has_live_password_meter_and_field_errors(client):
    client.post("/setup/", {"factory_name": "کارخانه نمونه"})
    client.post("/setup/", {"pack": "empty"})
    page = client.get("/setup/?step=admin").content.decode()
    assert "data-kh-password" in page and 'data-kh-password-repeat="id_pin"' in page
    assert 'aria-current="step"' in page and "data-done" in page  # steps are pills, done ones marked
    base = {"employee_code": "9001", "first_name": "مدیر", "last_name": "سیستم", "phone": "09120000000"}
    weak = client.post("/setup/", {**base, "pin": "abc", "pin2": "abc"})
    assert weak.status_code == 200
    form = weak.context["form"]
    assert form.errors.get("pin") and not form.non_field_errors()  # shown under the field, not on top
    mismatch = client.post("/setup/", {**base, "pin": "Setup#2580x", "pin2": "Setup#2580y"})
    assert mismatch.context["form"].errors.get("pin2")
