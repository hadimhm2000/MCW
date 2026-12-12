"""Step 3.6: form library, «ثبت درخواست» page and visibility (also by direct URL and raw SQL)."""

from __future__ import annotations

import pytest

from core.tests.test_rls import as_app
from forms import library

pytestmark = pytest.mark.django_db


def _titles(rows):
    return {f.title for f in rows}


def test_visibility_by_unit_template_and_person(forms_world):
    w = forms_world
    assert _titles(library.visible_forms(w["worker"])) == {"درخواست مرخصی", "اضافه‌کار"}
    assert _titles(library.visible_forms(w["repairer"])) == {"درخواست مرخصی", "اضافه‌کار", "درخواست قطعه یدکی"}
    assert "ارزیابی ماهانه" in _titles(library.visible_forms(w["mhead"]))  # head template
    assert "فرم ویژه" in _titles(library.visible_forms(w["worker_b"]))
    assert "پیش‌نویس" not in _titles(library.visible_forms(w["worker_b"]))


def test_direct_url_outside_visibility_is_404(forms_world, login_as):
    w = forms_world
    client = login_as(w["worker"])
    assert client.get(f"/forms/{w['leave'].pk}/").status_code == 200
    for key in ("spare", "heads_only", "personal", "draft"):
        assert client.get(f"/forms/{w[key].pk}/").status_code == 404, key
    assert client.post(f"/forms/{w['spare'].pk}/favorite/").status_code == 302
    assert library.favorites(w["worker"]) == []


def test_raw_sql_hides_forms_outside_visibility(forms_world):
    w = forms_world
    with as_app(w["worker"].pk) as cur:
        cur.execute("SELECT title FROM forms")
        assert {r[0] for r in cur.fetchall()} == {"درخواست مرخصی", "اضافه‌کار"}
        cur.execute("SELECT count(*) FROM form_versions")
        assert cur.fetchone()[0] == 2


def test_persian_search_and_tabs(forms_world, login_as):
    w = forms_world
    assert _titles(library.search(w["worker"], "مرخصي")) == {"درخواست مرخصی"}  # Arabic ya
    assert _titles(library.search(w["worker"], "استحقاقی")) == {"درخواست مرخصی"}  # keyword
    assert _titles(library.search(w["worker"], "قطعه")) == set()  # exists but not visible
    client = login_as(w["worker"])
    page = client.get("/forms/?tab=all").content.decode()
    assert "منابع انسانی" in page and "درخواست مرخصی" in page and "درخواست قطعه یدکی" not in page
    unit = client.get("/forms/?tab=unit").content.decode()
    assert "درخواست مرخصی" in unit and f"/forms/{w['overtime'].pk}/" not in unit  # only my unit's forms
    found = client.get("/forms/?q=مرخصی", HTTP_HX_REQUEST="true").content.decode()
    assert "درخواست مرخصی" in found


def test_favorites(forms_world, login_as):
    w = forms_world
    login_as(w["worker"]).post(f"/forms/{w['leave'].pk}/favorite/")
    assert _titles(library.favorites(w["worker"])) == {"درخواست مرخصی"}
    library.toggle_favorite(w["worker"], w["leave"])
    assert library.favorites(w["worker"]) == []


def test_admin_manages_categories_and_visibility(forms_world, admin_person, login_as):
    w = forms_world
    client = login_as(admin_person)
    client.post("/admin/forms/categories/", {"name": "ایمنی"})
    assert "ایمنی" in client.get("/admin/forms/categories/").content.decode()
    client.post(
        f"/admin/forms/{w['spare'].pk}/settings/",
        {"section": "visibility", "target_type": "person", "target_id": w["worker"].pk},
    )
    assert "درخواست قطعه یدکی" in _titles(library.visible_forms(w["worker"]))
    client.post(
        f"/admin/forms/{w['spare'].pk}/settings/",
        {"section": "visibility", "target_type": "person", "target_id": w["worker"].pk, "on": "0"},
    )
    assert "درخواست قطعه یدکی" not in _titles(library.visible_forms(w["worker"]))
    client.post(
        f"/admin/forms/{w['leave'].pk}/settings/",
        {
            "section": "flow",
            "count": "0",
            "mode_0": "approve",
            "positions_0": [w["head_a"].pk],
            "direct": "1",
        },
    )
    w["leave"].flow.refresh_from_db()
    assert w["leave"].flow.steps == [{"mode": "approve", "positions": [w["head_a"].pk], "people": []}]
    assert login_as(w["worker"]).get("/admin/forms/").status_code in (302, 403)


def test_draft_cannot_be_published_from_settings(forms_world, admin_person):
    with pytest.raises(library.FormError):
        library.set_status(admin_person, forms_world["draft"], "published")
