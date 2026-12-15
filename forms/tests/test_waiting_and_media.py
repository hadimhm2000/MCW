"""A leave form sent to the supervisor shows on «کارها»; «فرم‌های درخواست‌شده»; pictures in answers."""

from __future__ import annotations

from typing import Any

import pytest

from core.files import store_upload
from forms import builder, submissions
from forms.models import StepDecision, SubmissionStep
from forms.tests.conftest import forms_world  # noqa: F401
from forms.tests.test_submissions import filled, fw, send  # noqa: F401
from letters.tests.test_compose_pages import png
from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


def test_leave_form_waits_on_the_tasks_page_and_in_requested_forms(fw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = fw
    sub = send(w, filled(w))
    client = login_as(w["sup"])
    board = client.get("/dashboard/").content.decode()
    assert "درخواست مرخصی" in board and f"/forms/s/{sub.pk}/" in board and "منتظر تأیید" in board
    page = client.get("/forms/mine/?tab=requested").content.decode()
    assert f"/forms/s/{sub.pk}/" in page and "منتظر تصمیم شما" in page
    submissions.decide(w["sup"], SubmissionStep.objects.get(submission=sub), StepDecision.APPROVED)
    page = client.get("/forms/mine/?tab=requested").content.decode()
    assert f"/forms/s/{sub.pk}/" in page and "تأیید کردید" in page  # decided forms stay in the list
    assert f"/forms/s/{sub.pk}/" not in client.get("/dashboard/").content.decode()
    mine = login_as(w["worker"]).get("/forms/mine/").content.decode()
    assert f"/forms/s/{sub.pk}/" in mine


def test_photo_answer_is_shown_as_a_picture(fw: dict[str, Any]) -> None:  # noqa: F811
    record = store_upload(owner=fw["worker"], data=png().read(), kind="photo", purpose="form")
    schema = {"steps": [{"title": "ع", "fields": [{"key": "pic", "type": "photo", "label": "عکس"}]}]}
    rows = builder.render_rows(schema, {"pic": record.pk})
    assert rows[1]["file_id"] == record.pk
    preview = builder.render_rows(schema, {"pic": record.pk}, preview=True)
    assert "file_id" not in preview[1]


def test_submitter_sees_the_approval(fw: dict[str, Any], login_as: Any) -> None:  # noqa: F811
    w = fw
    sub = send(w, filled(w))
    step = SubmissionStep.objects.get(submission=sub)
    assert login_as(w["sup"]).post(f"/forms/steps/{step.pk}/approve/").status_code == 302
    worker = login_as(w["worker"])
    page = worker.get(f"/forms/s/{sub.pk}/").content.decode()
    assert "تأییدشده" in page and "در انتظار" not in page, page[
        page.find("مسیر تأیید") : page.find("مسیر تأیید") + 1500
    ]
    assert "تأییدشده" in worker.get("/forms/mine/").content.decode()
