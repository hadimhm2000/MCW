"""Celery tasks of the forms app (they run as the trusted system, see core.celery_base)."""

from celery import shared_task


@shared_task
def process_import(job_id: int) -> str:
    """Turn an uploaded blank PDF/image into a draft form (sandboxed worker, see forms.form_import)."""
    from forms.form_import import process
    from forms.models import FormImport

    job = FormImport.objects.select_related("source_file", "form", "created_by").get(pk=job_id)
    return process(job).status


@shared_task
def render_print(log_id: int, verify_url: str) -> str:
    """Render one official PDF with Playwright (see forms.printing)."""
    from forms.models import PrintLog
    from forms.printing import render

    entry = PrintLog.objects.select_related("person", "letterhead__logo_file").get(pk=log_id)
    return render(entry, verify_url).status
