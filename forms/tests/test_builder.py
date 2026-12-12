"""Step 3.7: form builder, append-only versions, PDF/image import → draft that needs review."""

from __future__ import annotations

import io
import json
import shutil
import uuid
from typing import Any

import pytest
from django.db import DatabaseError, transaction
from PIL import Image

from core.tests.test_rls import as_app
from forms import builder, form_import
from forms.library import FormError, set_status
from forms.models import Form, FormImport, FormStatus, FormVersion, ImportStatus, Submission

pytestmark = pytest.mark.django_db

V1 = {
    "steps": [
        {
            "title": "اطلاعات",
            "fields": [
                {"key": "kind", "type": "choice", "label": "نوع", "options": ["استحقاقی", "استعلاجی"]},
                {
                    "key": "doc",
                    "type": "photo",
                    "label": "گواهی پزشک",
                    "show_if": {"field": "kind", "value": "استعلاجی"},
                },
                {"key": "days", "type": "number", "label": "تعداد روز", "unit": "روز", "required": True},
            ],
        },
        {"title": "توضیح", "fields": [{"key": "note", "type": "text", "label": "توضیح"}]},
    ]
}


def _pdf(lines: list[str]) -> bytes:
    """A tiny valid text PDF (Helvetica) with one line per entry."""
    body = "BT /F1 14 Tf 50 780 Td " + " ".join(f"({t}) Tj 0 -30 Td" for t in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n{obj}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


# --- schema validation -------------------------------------------------------------------------


def test_schema_validation_messages() -> None:
    clean = builder.validate_schema(V1)
    assert [f["key"] for f in clean["steps"][0]["fields"]] == ["kind", "doc", "days"]
    bad: list[tuple[Any, str]] = [
        ({"steps": []}, "دست‌کم یک مرحله"),
        ({"steps": [{"fields": [{"type": "rocket", "label": "x"}]}]}, "نوع فیلد"),
        ({"steps": [{"fields": [{"type": "choice", "label": "x"}]}]}, "گزینه"),
        ({"steps": [{"fields": [{"type": "table", "label": "t"}]}]}, "ستون"),
        (
            {"steps": [{"fields": [{"key": "a", "type": "text", "label": "a", "show_if": {"field": "b"}}]}]},
            "پیش از آن",
        ),
        (
            {
                "steps": [
                    {
                        "fields": [
                            {"key": "a", "type": "text", "label": "a"},
                            {"key": "b", "type": "text", "label": "b", "show_if": {"field": "a"}},
                        ]
                    }
                ]
            },
            "انتخابی یا تیک",
        ),
    ]
    for raw, message in bad:
        with pytest.raises(FormError, match=message):
            builder.validate_schema(raw)
    dup = builder.validate_schema(
        {
            "steps": [
                {
                    "fields": [
                        {"key": "a", "type": "text", "label": "x"},
                        {"key": "a", "type": "text", "label": "y"},
                    ]
                }
            ]
        }
    )
    keys = [f["key"] for f in dup["steps"][0]["fields"]]
    assert len(set(keys)) == 2


def test_all_field_types_of_section_11_3_exist() -> None:
    assert set(builder.FIELD_TYPES) == {
        "text", "number", "date", "time", "choice", "multichoice", "checkbox", "table",
        "photo", "video", "voice", "signature", "person", "file",
    }  # fmt: skip


# --- versions ----------------------------------------------------------------------------------


def test_editing_creates_a_new_version_and_old_submissions_still_render(forms_world, admin_person) -> None:
    w = forms_world
    form = builder.create_form(admin_person, "مرخصی ساعتی")
    with pytest.raises(FormError, match="بدون فیلد"):
        builder.publish(admin_person, form)
    builder.save_draft(admin_person, form, V1)
    v1 = builder.publish(admin_person, form)
    form.refresh_from_db()
    assert (form.status, form.current_version_id, v1.version_no) == (FormStatus.PUBLISHED, v1.pk, 1)

    old = Submission.objects.create(
        form_version=v1, submitter=w["worker"], data={"kind": "استعلاجی", "days": 2}, client_uuid=uuid.uuid4()
    )
    v2_schema = json.loads(json.dumps(V1))
    v2_schema["steps"][0]["fields"][2]["label"] = "تعداد روزهای مرخصی"
    draft = builder.save_draft(admin_person, form, v2_schema)
    assert draft.version_no == 2 and draft.published_at is None
    form.refresh_from_db()
    assert form.current_version_id == v1.pk  # a draft does not change what people fill
    builder.publish(admin_person, form)

    v1.refresh_from_db()
    assert v1.schema["steps"][0]["fields"][2]["label"] == "تعداد روز"
    old.refresh_from_db()
    rows = builder.render_rows(old.form_version.schema, old.data)
    labels = [r["field"]["label"] for r in rows if "field" in r]
    assert "تعداد روز" in labels and "تعداد روزهای مرخصی" not in labels
    assert "گواهی پزشک" in labels  # condition met: kind = استعلاجی
    shown = builder.render_rows(v1.schema, {"kind": "استحقاقی"})
    assert "گواهی پزشک" not in [r["field"]["label"] for r in shown if "field" in r]
    assert list(form.versions.order_by("version_no").values_list("version_no", flat=True)) == [1, 2]


def test_published_version_is_frozen_in_the_database(forms_world, admin_person) -> None:
    form = builder.create_form(admin_person, "فرم")
    builder.save_draft(admin_person, form, V1)
    v1 = builder.publish(admin_person, form)
    with pytest.raises(DatabaseError), transaction.atomic():
        FormVersion.objects.filter(pk=v1.pk).update(schema={"steps": []})
    with pytest.raises(DatabaseError), transaction.atomic():
        FormVersion.objects.filter(pk=v1.pk).delete()


def test_unpublished_draft_is_hidden_from_users_by_rls(forms_world, admin_person) -> None:
    w = forms_world
    form = w["leave"]
    builder.save_draft(admin_person, form, V1)  # v2 draft of a form the worker can use
    with as_app(w["worker"].pk) as cur:
        cur.execute("SELECT version_no FROM form_versions WHERE form_id = %s", [form.pk])
        assert {r[0] for r in cur.fetchall()} == {1}
    with as_app(admin_person.pk) as cur:
        cur.execute("SELECT version_no FROM form_versions WHERE form_id = %s", [form.pk])
        assert {r[0] for r in cur.fetchall()} == {1, 2}


def test_only_builders_may_build(forms_world) -> None:
    with pytest.raises(FormError):
        builder.create_form(forms_world["worker"], "x")


# --- PDF / image import ------------------------------------------------------------------------


def test_build_schema_from_persian_lines() -> None:
    result = {
        "method": "text",
        "pages": [
            {
                "lines": [
                    {"text": "فرم درخواست مرخصی", "top": 20, "size": 18},
                    {"text": "نام و نام خانوادگی: ............ تاریخ: ........", "top": 60, "size": 11},
                    {"text": "تعداد روز: ......", "top": 90, "size": 11},
                    {"text": "☐ استحقاقی ☐ استعلاجی", "top": 120, "size": 11},
                    {"text": "این فرم باید سه روز پیش از مرخصی تحویل شود", "top": 150, "size": 9},
                    {"text": "امضای درخواست‌کننده: ________", "top": 300, "size": 11},
                ],
                "tables": [{"top": 200, "header": ["ردیف", "شرح", ""], "rows": 4}],
            }
        ],
    }
    title, schema = form_import.build_schema(result)
    assert title == "فرم درخواست مرخصی"
    fields = schema["steps"][0]["fields"]
    assert [(f["label"], f["type"]) for f in fields] == [
        ("نام و نام خانوادگی", "person"),
        ("تاریخ", "date"),
        ("تعداد روز", "number"),
        ("استحقاقی", "checkbox"),
        ("استعلاجی", "checkbox"),
        ("جدول", "table"),
        ("امضای درخواست‌کننده", "signature"),
    ]
    assert fields[5]["columns"] == ["ردیف", "شرح"]
    assert schema["steps"][0]["title"] == "صفحه 1"


def test_pdf_import_makes_a_draft_that_cannot_be_published_without_review(
    forms_world, admin_person, login_as
) -> None:
    pdf = _pdf(["Leave request form", "Name: ..........", "Date: ..........", "Signature: ..........."])
    job = form_import.start_import(admin_person, pdf, "leave.pdf")
    # Celery runs eagerly in tests, but only after commit: run the task body directly here
    job = form_import.process(FormImport.objects.get(pk=job.pk))
    assert job.status == ImportStatus.DONE, job.error
    assert job.method == "text" and job.pages == 1 and len(job.page_files) == 1
    form = Form.objects.get(pk=job.form_id)
    assert form.needs_review and form.status == FormStatus.DRAFT
    assert form.title == "Leave request form"
    draft = builder.draft_of(form)
    assert draft is not None and draft.from_import
    types = [f["type"] for f in draft.schema["steps"][0]["fields"]]
    assert types == ["person", "date", "signature"]

    # 1) not edited yet -> refused, also through the settings page path
    with pytest.raises(FormError, match="ویرایش و ذخیره"):
        builder.publish(admin_person, form, reviewed=True)
    with pytest.raises(FormError):
        set_status(admin_person, form, FormStatus.PUBLISHED)
    # 2) edited but not confirmed -> refused
    builder.save_draft(admin_person, form, draft.schema)
    form.refresh_from_db()
    with pytest.raises(FormError, match="تأیید کنید"):
        builder.publish(admin_person, form, reviewed=False)
    # 3) edited and confirmed -> published, review flag cleared
    client = login_as(admin_person)
    page = client.get(f"/admin/forms/{form.pk}/build/")
    assert page.status_code == 200
    html = page.content.decode()
    assert "فرم اصلی" in html and "همیشه کامل نیست" in html
    client.post(f"/admin/forms/{form.pk}/build/", {"action": "publish"})
    form.refresh_from_db()
    assert form.status == FormStatus.DRAFT
    client.post(f"/admin/forms/{form.pk}/build/", {"action": "publish", "reviewed": "1"})
    form.refresh_from_db()
    assert form.status == FormStatus.PUBLISHED and not form.needs_review
    # the page previews are readable by builders only
    preview = job.page_files[0]
    assert client.get(f"/files/{preview}/").status_code in (200, 302)
    assert login_as(forms_world["worker"]).get(f"/files/{preview}/").status_code in (403, 404)


def test_admin_edit_during_processing_is_not_overwritten(forms_world, admin_person) -> None:
    job = form_import.start_import(admin_person, _pdf(["Title", "Name: ......"]), "f.pdf")
    builder.save_draft(admin_person, job.form, V1)
    form_import.process(FormImport.objects.get(pk=job.pk))
    assert builder.draft_of(job.form).schema["steps"][0]["fields"][0]["key"] == "kind"  # type: ignore[union-attr]


@pytest.mark.skipif(shutil.which("tesseract") is not None, reason="OCR installed: result differs")
def test_image_without_ocr_still_gives_an_empty_draft(forms_world, admin_person) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(buf, "PNG")
    job = form_import.start_import(admin_person, buf.getvalue(), "scan.png", "فرم اسکن")
    job = form_import.process(FormImport.objects.get(pk=job.pk))
    assert job.status == ImportStatus.DONE and job.method == "none" and job.found_fields == 0
    with pytest.raises(FormError):
        builder.publish(admin_person, job.form, reviewed=True)


def test_broken_file_fails_honestly(forms_world, admin_person, monkeypatch) -> None:
    job = form_import.start_import(admin_person, _pdf(["x"]), "f.pdf")
    monkeypatch.setattr(form_import, "run_worker", lambda data, workdir: {"error": "timeout"})
    job = form_import.process(FormImport.objects.get(pk=job.pk))
    assert job.status == ImportStatus.FAILED and "دستی" in job.error


# --- pages -------------------------------------------------------------------------------------


def test_builder_pages(forms_world, admin_person, login_as) -> None:
    w = forms_world
    assert login_as(w["worker"]).get("/admin/forms/new/").status_code in (302, 403)
    client = login_as(admin_person)
    assert client.get("/admin/forms/new/").status_code == 200
    assert "همیشه کامل نیست" in client.get("/admin/forms/import/").content.decode()
    response = client.post("/admin/forms/new/", {"title": "بازدید ایمنی"})
    form = Form.objects.get(title="بازدید ایمنی")
    assert response.status_code == 302 and response["Location"].endswith(f"/admin/forms/{form.pk}/build/")
    page = client.get(f"/admin/forms/{form.pk}/build/").content.decode()
    assert "khFormBuilder" in page and "مرحله تازه (صفحه تازه)" in page
    client.post(f"/admin/forms/{form.pk}/build/", {"action": "save", "schema": json.dumps(V1)})
    client.post(f"/admin/forms/{form.pk}/build/", {"action": "publish"})
    form.refresh_from_db()
    assert form.status == FormStatus.PUBLISHED
    bad = client.post(f"/admin/forms/{form.pk}/build/", {"action": "save", "schema": "{"}, follow=True)
    assert "خوانده نشد" in bad.content.decode()
    version_page = client.get(f"/admin/forms/{form.pk}/versions/1/").content.decode()
    assert "گواهی پزشک" in version_page and "استعلاجی" in version_page
    # blank-form confirmation is required for imports
    upload = io.BytesIO(_pdf(["x"]))
    upload.name = "f.pdf"
    before = Form.objects.count()
    client.post("/admin/forms/import/", {"file": upload})
    assert Form.objects.count() == before
