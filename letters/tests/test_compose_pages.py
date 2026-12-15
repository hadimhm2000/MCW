"""Letter pages as the app role: create, edit, attach several files, «امضا و ارسال», see the picture."""

from __future__ import annotations

import io
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from forms.tests.test_submissions import PIN, ink
from letters.models import Letter, LetterFile
from letters.tests.test_letters import lw  # noqa: F401
from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


def png(name: str = "photo.png") -> SimpleUploadedFile:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def test_new_letter_with_pictures_then_sign_and_send(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = lw
    client = login_as(w["mgr"])
    response = client.post(
        "/letters/new/",
        {
            "subject": "گزارش",
            "body": "متن",
            "to": [w["mhead"].pk],
            "then": "sign",
            "attachment": [png("a.png"), png("b.png")],
        },
    )
    letter = Letter.objects.get(subject="گزارش")  # the draft row is readable by its sender (RLS)
    assert response.status_code == 302 and response["Location"].endswith(f"/letters/{letter.pk}/edit/?sign=1")
    assert LetterFile.objects.filter(letter=letter).count() == 2
    page = client.get(response["Location"])
    assert page.status_code == 200
    assert "stage: 'sign'" in page.content.decode()  # the signature sheet opens by itself
    sent = client.post(f"/letters/{letter.pk}/send/", {"signature": ink(), "pin": PIN})
    assert sent.status_code == 302 and sent["Location"] == f"/letters/{letter.pk}/"
    reader = login_as(w["mhead"]).get(f"/letters/{letter.pk}/").content.decode()
    assert reader.count('class="kh-media__img') == 2


def test_draft_edit_page_opens(lw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    client = login_as(lw["mgr"])
    client.post("/letters/new/", {"subject": "پیش‌نویس", "to": [lw["mhead"].pk]})
    letter = Letter.objects.get(subject="پیش‌نویس")
    assert client.get(f"/letters/{letter.pk}/edit/").status_code == 200
