"""Base UI layer: templates render, filters, PWA files, style guide."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.template import Context, Template

from core.templatetags.fa import format_jdate, format_jdatetime, to_fa_digits

pytestmark = pytest.mark.django_db


def test_jalali_and_persian_digits():
    dt = datetime(2026, 12, 10, 14, 56, tzinfo=ZoneInfo("UTC"))  # 18:26 in Tehran
    assert format_jdate(dt) == "۱۹ آذر ۱۴۰۵"
    assert format_jdatetime(dt) == "۱۹ آذر ۱۴۰۵، ساعت ۱۸:۲۶"
    assert to_fa_digits("1405/09/19") == "۱۴۰۵/۰۹/۱۹"


def test_status_badge_has_icon_and_word():
    html = Template('{% load fa %}{% status_badge "urgent" %}').render(Context())
    assert "<svg" in html and "فوری" in html and "kh-badge--urgent" in html


def test_manifest_and_service_worker(client):
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.json()["dir"] == "rtl" and m.json()["lang"] == "fa"
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and sw["Service-Worker-Allowed"] == "/"
    assert b"/offline/" in sw.content
    assert client.get("/offline/").status_code == 200


def test_styleguide_only_in_dev(client, settings):
    settings.STYLEGUIDE_ENABLED = False
    assert client.get("/dev/styleguide/").status_code == 404
    settings.STYLEGUIDE_ENABLED = True
    page = client.get("/dev/styleguide/")
    assert page.status_code == 200
    body = page.content.decode()
    assert 'dir="rtl"' in body and 'lang="fa"' in body
    for marker in (
        "kh-btn--primary",
        "kh-btn--success",
        "kh-btn--danger",
        "kh-badge--ok",
        "kh-avatar",
        "kh-empty",
        "kh-modal",
        "kh-bottom-nav",
        "kh-counter",
    ):
        assert marker in body, marker


def test_home_requires_login_then_renders(client, login_as, make_person):
    assert client.get("/").status_code == 302
    c = login_as(make_person())
    page = c.get("/")
    assert page.status_code == 200 and "سلام" in page.content.decode()


def test_css_uses_logical_properties_only():
    import re
    from pathlib import Path

    from django.conf import settings

    for name in ("tokens.css", "app.css"):
        css = (Path(settings.BASE_DIR) / "static" / "css" / name).read_text(encoding="utf-8")
        assert not re.search(r"(?<![-\w])(margin|padding|border)-(left|right)\b", css), name
        assert not re.search(r"(?<![-\w])(left|right)\s*:", css), name
        assert "text-align: left" not in css and "text-align: right" not in css
