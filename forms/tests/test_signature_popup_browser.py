"""The signature bottom sheet in a real browser: a short drawing is refused on the page, a real one
is posted with the PIN and the recipient, and the server accepts the drawn image."""

from __future__ import annotations

import shutil
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings

from forms import signing
from forms.tests.test_submissions import PIN, filled, fw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
playwright = pytest.importorskip("playwright.sync_api")


def _static_page(html: str, root: Path) -> Path:
    shutil.copytree(Path(settings.BASE_DIR) / "static", root / "static")
    html = html.replace('src="/static/', 'src="static/').replace('href="/static/', 'href="static/')
    page = root / "page.html"
    page.write_text(html, encoding="utf-8")
    return page


@pytest.mark.parametrize("mobile", [True, False])
def test_signature_sheet_posts_a_drawing_the_server_accepts(fw, login_as, tmp_path, mobile) -> None:  # noqa: F811
    sub = filled(fw)
    html = login_as(fw["worker"]).get(f"/forms/s/{sub.pk}/").content.decode()
    page_file = _static_page(html, tmp_path)
    posted: dict[str, list[str]] = {}
    errors: list[str] = []

    def capture(route: Any, request: Any) -> None:
        if request.method == "POST" and request.url.endswith("/sign/"):
            posted.update(urllib.parse.parse_qs(request.post_data))
            route.fulfill(body="ok")
        elif request.method == "POST":
            route.fulfill(body="")
        else:
            route.continue_()

    viewport = {"width": 390, "height": 800} if mobile else {"width": 1280, "height": 800}
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=settings.PLAYWRIGHT_CHROMIUM or None)
        page = browser.new_context(viewport=viewport, has_touch=mobile).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", capture)
        page.goto(page_file.as_uri())
        page.get_by_role("button", name="امضا و ارسال").click()
        page.get_by_role("button", name="ارسال", exact=True).click()
        sheet = page.locator("form.kh-sheet")
        sheet.wait_for(state="visible", timeout=5000)
        page.fill("#kh-sign-pin", PIN)
        sheet.locator("button.kh-btn--primary").click()  # nothing drawn yet
        assert "کوتاه" in sheet.locator(".kh-sheet__err").inner_text()
        assert not posted
        box = page.locator("form.kh-sheet canvas").bounding_box()
        page.mouse.move(box["x"] + 20, box["y"] + 150)
        page.mouse.down()
        for i in range(1, 12):
            page.mouse.move(box["x"] + 20 + i * 25, box["y"] + (40 if i % 2 else 150), steps=4)
        page.mouse.up()
        sheet.locator("button.kh-btn--primary").click()
        page.wait_for_timeout(300)
        browser.close()
    assert [e for e in errors if "ServiceWorker" not in e] == []
    assert posted["pin"] == [PIN] and posted["recipient"] == ["direct"]
    signing.check_image(posted["signature"][0])  # the server accepts what the page drew
