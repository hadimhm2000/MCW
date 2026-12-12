"""File service: magic bytes, limits, EXIF stripping, signed URLs, permissions."""

import io
import time
from datetime import timedelta
from unittest import mock

import pytest
from PIL import Image

from core.config import set_setting
from core.files import FileRejectedError, check_upload, signed_url, store_upload
from core.models import StoredFile

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def jpeg_with_gps(size=(64, 48)):
    img = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"  # Make
    exif[0x8825] = {1: "N", 2: (35.0, 41.0, 0.0)}  # GPS IFD
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif)
    return out.getvalue()


def test_wrong_type_is_rejected():
    with pytest.raises(FileRejectedError):
        check_upload(PDF, "photo")
    with pytest.raises(FileRejectedError):
        check_upload(b"just some text, not a picture", "photo")


def test_spoofed_extension_is_rejected(make_person):
    # An executable/script renamed to .jpg: content decides, not the name.
    fake = b"MZ\x90\x00" + b"\x00" * 200
    with pytest.raises(FileRejectedError):
        store_upload(owner=make_person(), data=fake, kind="photo", original_name="holiday.jpg")
    html = b"<html><script>alert(1)</script></html>"
    with pytest.raises(FileRejectedError):
        store_upload(owner=make_person(), data=html, kind="doc", original_name="report.pdf")


def test_oversize_file_is_rejected_using_settings(make_person):
    set_setting("media.limits", {"doc": {"max_mb": 1}}, actor=None)
    big = PDF + b"0" * (1024 * 1024 + 10)
    with pytest.raises(FileRejectedError) as exc:
        check_upload(big, "doc")
    assert "مگابایت" in str(exc.value)


def test_exif_and_gps_are_stripped_and_image_is_resized(make_person):
    set_setting("files.image_max_px", 320, actor=None)
    data = jpeg_with_gps(size=(1000, 800))
    assert b"SecretCam" in data
    record = store_upload(owner=make_person(), data=data, kind="photo", purpose="profile_photo")
    from django.core.files.storage import default_storage

    stored = default_storage.open(record.storage_path).read()
    assert b"SecretCam" not in stored
    with Image.open(io.BytesIO(stored)) as img:
        assert not img.getexif()
        assert max(img.size) <= 320
    assert record.mime == "image/jpeg" and len(record.sha256) == 64


def test_pdf_is_stored_with_record(make_person):
    owner = make_person()
    record = store_upload(owner=owner, data=PDF, kind="doc", original_name="a.pdf")
    assert record.owner == owner and record.mime == "application/pdf" and record.expires_at is not None


def test_virus_scanner_hook_can_reject(settings, make_person):
    settings.FILE_SCANNER = "core.tests.test_files.AlwaysInfected"
    with pytest.raises(FileRejectedError):
        store_upload(owner=make_person(), data=PDF, kind="doc")


class AlwaysInfected:
    def scan(self, data, mime):
        return "infected"


def test_signed_url_works_then_expires(client, make_person):
    record = store_upload(owner=make_person(), data=PDF, kind="doc")
    url = signed_url(record)
    assert client.get(url).status_code == 200
    with mock.patch("django.core.signing.time.time", return_value=time.time() + 3600):
        assert client.get(url).status_code == 404  # expired
    tampered = url.replace(url.split("/")[-2][-4:], "abcd")
    assert client.get(tampered).status_code == 404


def test_download_checks_permission(org_tree, make_person, login_as):
    owner, stranger = make_person(), make_person()
    org_tree["worker_a"].assignments.create(person=stranger)
    record = store_upload(owner=owner, data=PDF, kind="doc")
    client = login_as(stranger)
    assert client.get(f"/files/{record.pk}/").status_code == 404
    client = login_as(owner)
    response = client.get(f"/files/{record.pk}/")
    assert response.status_code == 302 and "/files/d/" in response["Location"]


def test_upload_endpoint_requires_login_and_permission(client, make_person, login_as, admin_person):
    assert client.post("/files/upload", {"kind": "doc"}).status_code == 403
    user = make_person()
    c = login_as(user)
    resp = c.post("/files/upload", {"kind": "logo", "file": io.BytesIO(PDF)})
    assert resp.status_code == 403
    c = login_as(admin_person)
    png = io.BytesIO()
    Image.new("RGBA", (10, 10)).save(png, format="PNG")
    png.seek(0)
    png.name = "logo.png"
    resp = c.post("/files/upload", {"kind": "logo", "purpose": "logo", "file": png})
    assert resp.status_code == 201
    assert StoredFile.objects.get(pk=resp.json()["id"]).mime == "image/png"


def test_retention_purge(make_person):
    from django.utils import timezone

    from core.files import purge_expired

    record = store_upload(owner=make_person(), data=PDF, kind="doc")
    assert purge_expired(timezone.now() + timedelta(days=400)) == 1
    record.refresh_from_db()
    assert record.deleted_at is not None
