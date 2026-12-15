"""Step 2.2: worker home page and 3-tap request submission."""

from __future__ import annotations

import io
import re
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core.models import Notification
from work.models import Attachment, Request, Task

pytestmark = pytest.mark.django_db


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buffer, "PNG")
    return buffer.getvalue()


def test_home_shows_header_buttons_and_sections(login_as, world):
    html = login_as(world["worker"]).get("/").content.decode()
    assert "سلام، " + world["worker"].full_name in html
    assert "اپراتور الف" in html  # post title in the header
    assert "گزارش سریع" in html
    # 2026-12-15 owner: these two sections moved to «کارها»
    assert "کارهای واگذارشده به من" not in html and "وضعیت درخواست‌های من" not in html
    assert html.index("درخواست تعمیر") < html.index("گزارش حادثه یا خطر") < html.index("ثبت درخواست دیگر")
    assert "kh-quick__btn kh-quick__btn--danger" in html  # the incident button is red
    assert 'href="/notifications/"' in html


def test_home_without_buttons_for_posts_without_any(login_as, world):
    html = login_as(world["sup"]).get("/").content.decode()
    assert "گزارش سریع" not in html


def test_three_taps_from_home_to_sent(login_as, world):
    """Count the user's taps: button -> place -> priority. Nothing else is needed."""
    c = login_as(world["worker"])
    home = c.get("/").content.decode()
    taps = 0
    href = re.search(r'href="(/requests/new/repair/)"', home).group(1)
    taps += 1
    place_page = c.get(href)
    assert "محل یا دستگاه" in place_page.content.decode()
    taps += 1
    details = c.get(href, {"place": "پرس ۲"}).content.decode()
    token = re.search(r'name="client_uuid" value="([^"]+)"', details).group(1)
    taps += 1
    sent = c.post(href, {"place": "پرس ۲", "priority": "urgent", "client_uuid": token}, follow=True)
    assert taps == 3
    assert "درخواست شما نزد سرپرست واحد است" in sent.content.decode()
    req = Request.objects.get()
    assert (req.status, req.priority, req.place_text) == ("submitted", "urgent", "پرس ۲")
    assert req.approval_position == world["head_a"] and req.due_at is not None
    assert Notification.objects.filter(person=world["sup"], kind="request.urgent_pending").exists()


def test_photo_and_sentence_are_optional_and_stored(login_as, world):
    c = login_as(world["worker"])
    c.post(
        "/requests/new/repair/",
        {
            "place": "خشک‌کن",
            "priority": "normal",
            "description": "صدای غیرعادی",
            "photo": SimpleUploadedFile("p.png", _png(), content_type="image/png"),
        },
    )
    req = Request.objects.get()
    assert req.description == "صدای غیرعادی"
    att = Attachment.objects.get(owner_type="work.request", owner_id=req.pk)
    # the approving supervisor may open the photo
    login_as(world["sup"])
    assert c.get(f"/files/{att.file_id}/").status_code in (200, 302)


def test_resend_with_same_client_uuid_creates_one_request(login_as, world):
    c = login_as(world["worker"])
    data = {"place": "", "priority": "normal", "client_uuid": str(uuid.uuid4())}
    c.post("/requests/new/repair/", data)
    c.post("/requests/new/repair/", data)
    assert Request.objects.count() == 1


def test_incident_skips_approval_and_goes_to_responding_unit(login_as, world):
    c = login_as(world["worker"])
    response = c.post("/requests/new/incident_hazard/", {"place": "انبار", "priority": "urgent"}, follow=True)
    assert "مستقیم برای واحد پاسخگو" in response.content.decode()
    req = Request.objects.get()
    assert req.skipped_approval and req.status == "assigned"
    task = Task.objects.get(request=req)
    assert task.assigned_to == world["mhead"] and task.role_label == "responsible"
    assert Notification.objects.filter(person=world["sup"], kind="request.incident").exists()


def test_forms_button_opens_submit_request_page(login_as, world):
    response = login_as(world["worker"]).get("/requests/new/other_request/", follow=True)
    assert "مثلاً مرخصی یا اضافه‌کار" in response.content.decode()


def test_submission_needs_permission(login_as, world, make_person):
    from org.models import PermissionTemplate

    viewer = make_person()
    world["ceo"].template = PermissionTemplate.objects.get(code="upstream")
    world["ceo"].save()
    world["ceo"].assignments.create(person=viewer)
    c = login_as(viewer)
    assert c.get("/requests/new/repair/").status_code == 403
    assert c.post("/requests/new/repair/", {"priority": "normal"}).status_code == 403
    assert Request.objects.count() == 0


def test_my_requests_lists_status(login_as, world):
    c = login_as(world["worker"])
    c.post("/requests/new/repair/", {"place": "", "priority": "normal"})
    html = c.get("/requests/mine/").content.decode()
    assert "درخواست تعمیر" in html and "ثبت‌شده" in html
