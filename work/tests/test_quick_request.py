"""The "+" in the bottom bar opens the quick request sheet."""

import pytest

pytestmark = pytest.mark.django_db


def test_quick_sheet_partial_and_full_page(login_as, world):
    c = login_as(world["worker"])
    sheet = c.get("/quick/", HTTP_HX_REQUEST="true").content.decode()
    assert "ثبت درخواست سریع" in sheet and "<html" not in sheet
    page = c.get("/quick/").content.decode()
    assert "ثبت درخواست سریع" in page and "<html" in page


def test_quick_sheet_needs_login(client):
    assert client.get("/quick/").status_code in (302, 403)
