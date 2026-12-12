"""Step 3.9: letterheads, official PDF print, print logs, QR verification, sample forms."""

from __future__ import annotations

import io
from typing import Any

import pytest
from PIL import Image

from core.configio import FORMAT, apply_config, export_config, read_pack
from core.models import ActivityEvent
from core.rls import rls_context
from forms import letterheads, printing, submissions
from forms.library import FormError
from forms.models import Form, Letterhead, PrintLog, PrintStatus
from forms.tests.test_submissions import PIN, filled, fw, send  # noqa: F401

pytestmark = pytest.mark.django_db
TOKEN = "fixed-test-token-1234567890abcdef"


def _logo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), (29, 78, 216)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def lh(admin_person) -> Letterhead:
    return letterheads.save(
        admin_person,
        name="سربرگ نمونه",
        fields={"company": "کارخانه نمونه", "address": "نشانی آزمایشی", "phone": "021-000"},
        logo=_logo(),
        logo_name="logo.png",
    )


def test_ordinary_users_get_no_button_and_the_api_refuses(fw, lh, login_as) -> None:  # noqa: F811
    w = fw
    sub = send(w, filled(w))
    client = login_as(w["worker"])
    page = client.get(f"/forms/s/{sub.pk}/").content.decode()
    assert "چاپ با سربرگ" not in page
    assert client.post(f"/forms/s/{sub.pk}/print/").status_code == 403
    api = client.post(f"/api/print/submission/{sub.pk}/")
    assert api.status_code == 403 and "چاپ رسمی" in api.json()["error"]
    # a supervisor without print.official is refused too
    assert login_as(w["sup"]).post(f"/api/print/submission/{sub.pk}/").status_code == 403
    assert not PrintLog.objects.exists()


def test_no_letterhead_gives_a_clear_message(fw, login_as) -> None:  # noqa: F811
    w = fw
    sub = send(w, filled(w))
    page = login_as(w["mgr"]).get(f"/forms/s/{sub.pk}/").content.decode()
    assert "هنوز سربرگی تعریف نشده است" in page and "/admin/letterheads/" in page
    with rls_context(w["mgr"].pk), pytest.raises(FormError, match="سربرگی"):
        printing.request_print(w["mgr"], "submission", sub.pk, base_url="https://kh.test/")


def test_print_is_logged_rendered_downloaded_and_verified(fw, lh, login_as, monkeypatch) -> None:  # noqa: F811
    w = fw
    monkeypatch.setattr(printing, "new_token", lambda: TOKEN)
    sub = send(w, filled(w))
    client = login_as(w["mgr"])
    assert "چاپ با سربرگ" in client.get(f"/forms/s/{sub.pk}/").content.decode()
    response = client.post(f"/forms/s/{sub.pk}/print/")
    entry = PrintLog.objects.get()
    assert response["Location"] == f"/prints/{entry.pk}/"
    assert entry.person == w["mgr"] and entry.letterhead == lh and entry.status == PrintStatus.PENDING
    assert w["mgr"].full_name in entry.watermark_text and TOKEN not in entry.qr_token
    assert ActivityEvent.objects.filter(action="print.requested", object_id=str(entry.pk)).exists()

    html = printing.render_html(entry, "https://kh.test/v/x/")
    assert "کارخانه نمونه" in html and "<svg" in html and "data:image/png;base64" in html
    assert "تعداد روز" in html and sub.content_hash in html and entry.watermark_text in html
    entry = printing.render(entry, "https://kh.test/v/x/")
    assert entry.status == PrintStatus.DONE, "Playwright/Chromium must be installed"
    from django.core.files.storage import default_storage

    assert entry.pdf_file is not None
    with default_storage.open(entry.pdf_file.storage_path, "rb") as fh:
        assert fh.read(5) == b"%PDF-"

    assert client.get(f"/prints/{entry.pk}/").status_code == 200
    assert client.get(f"/prints/{entry.pk}/pdf/").status_code == 302
    entry.refresh_from_db()
    assert entry.downloads == 1
    assert ActivityEvent.objects.filter(action="print.downloaded", object_id=str(entry.pk)).exists()
    # nobody else gets the official PDF (not even through the file endpoint)
    assert login_as(w["mhead"]).get(f"/prints/{entry.pk}/pdf/").status_code == 404
    assert login_as(w["worker"]).get(f"/files/{entry.pdf_file_id}/").status_code == 404

    # public QR page: only «معتبر است» and minimal info, no login needed
    client.cookies.clear()
    page = client.get(f"/v/{TOKEN}/")
    text = page.content.decode()
    assert page.status_code == 200 and "معتبر است" in text and "درخواست مرخصی" in text
    assert w["worker"].full_name not in text and "کار شخصی" not in text
    assert client.get("/v/unknown-token/").status_code == 404
    monkeypatch.setattr(submissions, "verify", lambda s: False)
    assert "معتبر نیست" in client.get(f"/v/{TOKEN}/").content.decode()


def test_letterhead_admin_and_default(admin_person, login_as, fw) -> None:  # noqa: F811
    client = login_as(admin_person)
    assert login_as(fw["worker"]).get("/admin/letterheads/").status_code in (302, 403)
    client = login_as(admin_person)
    preview = client.post(
        "/admin/letterheads/preview/", {"name": "الف", "company": "شرکت تابعه", "phone": "۱۲۳"}
    )
    assert "شرکت تابعه" in preview.content.decode()
    upload = io.BytesIO(_logo())
    upload.name = "logo.png"
    client.post("/admin/letterheads/new/", {"name": "اصلی", "company": "کارخانه", "logo": upload})
    first = Letterhead.objects.get(name="اصلی")
    assert first.is_default and first.logo_file_id
    client.post("/admin/letterheads/new/", {"name": "شرکت تابعه", "unit": fw["maint"].pk, "is_default": "1"})
    first.refresh_from_db()
    second = Letterhead.objects.get(name="شرکت تابعه")
    assert second.is_default and not first.is_default  # exactly one default
    assert letterheads.for_unit(fw["maint"].pk) == second
    client.post(f"/admin/letterheads/{second.pk}/", {"action": "deactivate"})
    first.refresh_from_db()
    assert first.is_default and letterheads.for_unit(fw["maint"].pk) == first


def test_letterheads_and_forms_travel_with_the_configuration(fw, lh, admin_person) -> None:  # noqa: F811
    data = export_config()
    assert data["letterheads"][0]["name"] == "سربرگ نمونه" and data["letterheads"][0]["logo"].startswith(
        "data:"
    )
    assert any(f["title"] == "درخواست مرخصی" for f in data["forms"])
    Letterhead.objects.all().update(active=False, is_default=False)
    plan = apply_config(
        {"format": FORMAT, "version": 1, "letterheads": data["letterheads"]}, actor=admin_person
    )
    assert "سربرگ: سربرگ نمونه" in plan.create
    assert Letterhead.objects.filter(active=True, name="سربرگ نمونه", is_default=True).count() == 1


def test_tile_factory_pack_has_ten_editable_sample_forms(fw, admin_person) -> None:  # noqa: F811
    pack: dict[str, Any] = read_pack("tile_factory")
    assert len(pack["forms"]) == 11 and "letterheads" not in pack  # sample letterhead only in tests
    Form.objects.filter(title="درخواست مرخصی").update(title="درخواست مرخصی (قدیمی)")
    apply_config({"format": FORMAT, "version": 1, "forms": pack["forms"]}, actor=admin_person)
    leave = Form.objects.get(title="درخواست مرخصی")
    assert leave.current_version is not None
    assert leave.status == "published" and leave.current_version.version_no == 1
    titles = set(Form.objects.values_list("title", flat=True))
    assert {"درخواست اضافه‌کار", "درخواست قطعه یدکی", "مرخصی ساعتی"} <= titles
    # visible to everyone (root unit), editable like any other form
    from forms.library import can_open

    assert can_open(fw["worker"], leave)
    from forms import builder

    builder.save_draft(admin_person, leave, leave.current_version.schema)
    assert builder.draft_of(leave).version_no == 2  # type: ignore[union-attr]
