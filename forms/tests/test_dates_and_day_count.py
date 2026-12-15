"""2026-12-15 owner: leave dates from today on, and the day count fills itself."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

import jdatetime
import pytest
from django.core.management import call_command
from django.utils import timezone

from forms import submissions
from forms.builder import validate_schema
from forms.library import FormError
from forms.models import Form
from forms.tests.conftest import make_form

pytestmark = pytest.mark.django_db

LEAVE: dict[str, Any] = {
    "steps": [
        {
            "title": "نوع و تاریخ",
            "fields": [
                {
                    "key": "from_date",
                    "type": "date",
                    "label": "از تاریخ",
                    "required": True,
                    "min_today": True,
                },
                {"key": "to_date", "type": "date", "label": "تا تاریخ", "required": True, "min_today": True},
                {
                    "key": "days",
                    "type": "number",
                    "label": "تعداد روز",
                    "required": True,
                    "unit": "روز",
                    "days_between": ["from_date", "to_date"],
                },
            ],
        }
    ]
}


def jal(days_from_today: int) -> str:
    day = timezone.localdate() + timedelta(days=days_from_today)
    return str(jdatetime.date.fromgregorian(date=day).strftime("%Y/%m/%d"))


def test_schema_keeps_the_options_and_checks_the_sources() -> None:
    clean = validate_schema(LEAVE)
    fields = clean["steps"][0]["fields"]
    assert fields[0]["min_today"] is True and fields[2]["days_between"] == ["from_date", "to_date"]
    bad = {"steps": [{"title": "x", "fields": [{**LEAVE["steps"][0]["fields"][2]}]}]}
    with pytest.raises(FormError):
        validate_schema(bad)  # the dates must come before the count


def test_day_count_is_computed_and_past_dates_refused(forms_world: dict[str, Any]) -> None:
    form = make_form("مرخصی تست", schema=LEAVE, targets=[("unit", forms_world["unit"].pk)])
    worker = forms_world["worker"]
    sub = submissions.start(worker, form)
    with pytest.raises(FormError, match="پیش از امروز"):
        submissions.save_answers(worker, sub, {"from_date": jal(-1)})
    sub = submissions.save_answers(worker, sub, {"from_date": jal(0), "to_date": jal(5), "days": "99"})
    assert sub.data["days"] == 6  # both the first and the last day count
    with pytest.raises(FormError, match="پیش از تاریخ شروع"):
        submissions.save_answers(worker, sub, {"from_date": jal(7)})


def test_fill_page_marks_the_fields(forms_world: dict[str, Any], login_as: Any) -> None:
    form = make_form("مرخصی تست", schema=LEAVE, targets=[("unit", forms_world["unit"].pk)])
    client = login_as(forms_world["worker"])
    page = client.get(f"/forms/{form.pk}/fill/", follow=True).content.decode()
    assert 'data-kh-min="today"' in page and 'data-days-between="from_date,to_date"' in page


def test_pack_options_reach_installed_forms(forms_world: dict[str, Any]) -> None:
    plain: list[dict[str, Any]] = [
        {k: v for k, v in f.items() if k not in ("min_today", "days_between")}
        for f in LEAVE["steps"][0]["fields"]
    ]
    old = {"steps": [{"title": "x", "fields": plain}]}
    form = make_form("درخواست مرخصی ۲", schema=old)
    Form.objects.filter(pk=form.pk).update(title="درخواست مرخصی")
    Form.objects.filter(title="درخواست مرخصی").exclude(pk=form.pk).update(title="مرخصی قدیمی")
    out = io.StringIO()
    call_command("update_pack_form_options", "tile_factory", stdout=out)
    assert f"form {form.pk}" in out.getvalue()
    form.refresh_from_db()
    assert form.current_version is not None and form.current_version.version_no == 1  # preview only
    call_command("update_pack_form_options", "tile_factory", "--apply", stdout=out)
    form.refresh_from_db()
    assert form.current_version is not None
    fields = form.current_version.schema["steps"][0]["fields"]
    assert form.current_version.version_no == 2
    assert fields[0]["min_today"] and fields[2]["days_between"] == ["from_date", "to_date"]
