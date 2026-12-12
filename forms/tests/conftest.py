"""Form tests: the phase 2 `world` plus a few forms with different visibility."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from django.utils import timezone

from forms.library import refresh_search
from forms.models import Form, FormCategory, FormStatus, FormVersion, FormVisibility
from org.models import PermissionTemplate
from work.tests.conftest import world  # noqa: F401

SIMPLE_SCHEMA = {
    "steps": [
        {
            "title": "اطلاعات",
            "fields": [
                {"key": "from_date", "type": "date", "label": "از تاریخ", "required": True},
                {"key": "days", "type": "number", "label": "تعداد روز", "unit": "روز", "required": True},
                {"key": "reason", "type": "text", "label": "دلیل"},
            ],
        }
    ]
}


def make_form(
    title: str,
    *,
    keywords: str = "",
    targets: Sequence[tuple[str, int]] = (),
    category: Any = None,
    owner_unit: Any = None,
    confidentiality: str = "normal",
    schema: dict[str, Any] | None = None,
) -> Form:
    form = Form(
        title=title,
        keywords=keywords,
        category=category,
        owner_unit=owner_unit,
        confidentiality=confidentiality,
        status=FormStatus.PUBLISHED,
    )
    refresh_search(form)
    form.save()
    version = FormVersion.objects.create(
        form=form, version_no=1, schema=schema or SIMPLE_SCHEMA, published_at=timezone.now()
    )
    form.current_version = version
    form.save(update_fields=["current_version"])
    for target_type, target_id in targets:
        FormVisibility.objects.create(form=form, target_type=target_type, target_id=target_id)
    return form


@pytest.fixture
def forms_world(world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    w = world
    hr = FormCategory.objects.create(name="منابع انسانی")
    tech = FormCategory.objects.create(name="فنی")
    head_tpl = PermissionTemplate.objects.get(code="head")
    leave = make_form(
        "درخواست مرخصی",
        keywords="مرخصی استحقاقی",
        targets=[("unit", w["unit"].pk)],
        category=hr,
        owner_unit=w["unit"],
    )
    overtime = make_form("اضافه‌کار", targets=[("unit", w["unit"].pk)], category=hr)
    spare = make_form(
        "درخواست قطعه یدکی",
        keywords="قطعه",
        targets=[("unit", w["maint"].pk)],
        category=tech,
        owner_unit=w["maint"],
    )
    heads_only = make_form("ارزیابی ماهانه", targets=[("template", head_tpl.pk)], category=hr)
    personal = make_form("فرم ویژه", targets=[("person", w["worker_b"].pk)])
    draft = Form.objects.create(title="پیش‌نویس", status=FormStatus.DRAFT)
    return {
        **w,
        "leave": leave,
        "overtime": overtime,
        "spare": spare,
        "heads_only": heads_only,
        "personal": personal,
        "draft": draft,
        "hr": hr,
    }
