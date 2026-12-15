"""The grouped home menu: merged buttons, tabs on the merged pages, the admin page."""

from __future__ import annotations

from typing import Any

import pytest

from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


def test_admin_sees_one_admin_button_and_its_page(admin_person: Any, login_as: Any) -> None:
    client = login_as(admin_person)
    home = client.get("/").content.decode()
    assert "مدیریت سامانه" in home and "تنظیمات کارخانه" not in home
    page = client.get("/admin/").content.decode()
    assert "تنظیمات کارخانه" in page and "کتابخانه فرم" in page


def test_worker_has_no_admin_page_and_merged_pages_show_tabs(world: Any, login_as: Any) -> None:  # noqa: F811
    client = login_as(world["worker"])
    home = client.get("/").content.decode()
    assert "مدیریت سامانه" not in home and "وظایف" in home
    assert client.get("/admin/").status_code == 404
    alerts = client.get("/notifications/").content.decode()
    assert 'class="kh-tabs kh-tabs--section"' in alerts and "/announcements/" in alerts
