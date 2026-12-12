"""Build a DRAFT form from an uploaded blank PDF or image (map 11.3, «ساخت از PDF»).

1. start_import: store the file, create a draft form flagged needs_review, queue the Celery task.
2. process: run forms/import_worker.py in a sandboxed subprocess (empty temp dir, isolated Python,
   timeout, CPU/memory limits on POSIX), store the page previews and turn the result into a schema.
3. The result is only a draft: forms.builder.publish refuses it until an admin edits, saves and confirms.

Detection is a heuristic and is honest about it: lines that look like "label: ....." become fields,
the field type is guessed from words in the label, tables become table fields, one page = one step.
"""

from __future__ import annotations

import json
import os
import re
import subprocess  # nosec: fixed argument list, our own script
import sys
import tempfile
from pathlib import Path
from typing import Any

from django.core.files.storage import default_storage
from django.db import transaction

from core.activity import log_event
from core.config import get_int
from core.files import store_upload
from core.models import FileKind
from forms.builder import EMPTY_SCHEMA, field_count, validate_schema
from forms.library import _need_builder, refresh_search
from forms.models import Form, FormFlow, FormImport, FormStatus, FormVersion, ImportStatus
from identity.models import Person

WORKER = Path(__file__).resolve().parent / "import_worker.py"
HONEST_NOTE = (
    "تشخیص خودکار روی فرم‌های فارسی همیشه کامل نیست، به‌ویژه وقتی تصویر کج یا کم‌نور است. "
    "پس پیش‌نویس هیچ‌وقت مستقیم منتشر نمی‌شود و ویرایش ادمین الزامی است."
)
FILLER = re.compile(r"[.…_ـ]{3,}|[-–]{4,}")
LABEL_SPLIT = re.compile(r"\s*[:：]\s*")
CHECK_MARKS = "☐□▢◻❑"
TYPE_WORDS: list[tuple[str, tuple[str, ...]]] = [
    ("signature", ("امضا", "امضاء", "signature")),
    ("date", ("تاریخ", "date")),
    ("time", ("ساعت", "زمان", "time")),
    ("number", ("تعداد", "مبلغ", "مقدار", "شماره", "کد", "مدت", "number", "qty")),
    ("person", ("نام و نام خانوادگی", "نام متقاضی", "نام درخواست", "name")),
    ("photo", ("عکس", "تصویر", "photo")),
    ("file", ("پیوست", "attachment")),
]


def guess_type(label: str) -> str:
    low = label.lower()
    for ftype, words in TYPE_WORDS:
        if any(w in low for w in words):
            return ftype
    return "text"


def _labels_of(text: str) -> list[str]:
    """'نام: ..... تاریخ: .....' -> ['نام', 'تاریخ']; a plain sentence -> []."""
    if not (FILLER.search(text) or ":" in text or "：" in text):
        return []
    labels = []
    for chunk in FILLER.split(text):
        for part in LABEL_SPLIT.split(chunk):
            part = part.strip(" .-–:")
            if 1 < len(part) <= 60:
                labels.append(part)
    return labels


def build_schema(result: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Worker result -> (title guess, draft schema). Pure function, easy to test."""
    pages = result.get("pages") or []
    title = ""
    first = pages[0]["lines"] if pages and pages[0].get("lines") else []
    if first:
        biggest = max(first, key=lambda ln: (ln.get("size") or 0, -ln.get("top", 0)))
        if not _labels_of(biggest["text"]):
            title = biggest["text"][:200]
    steps = []
    for n, page in enumerate(pages, start=1):
        items: list[tuple[float, dict[str, Any]]] = []
        for line in page.get("lines", []):
            text = line["text"]
            if text == title:
                continue
            marks = (
                [m for m in re.split(f"[{CHECK_MARKS}]", text) if m.strip()]
                if any(c in text for c in CHECK_MARKS)
                else []
            )
            if marks:
                for label in marks:
                    items.append((line["top"], {"type": "checkbox", "label": label.strip()[:200]}))
                continue
            for label in _labels_of(text):
                items.append((line["top"], {"type": guess_type(label), "label": label}))
        for table in page.get("tables", []):
            columns = [c for c in table.get("header", []) if c]
            if columns:
                items.append((table["top"], {"type": "table", "label": "جدول", "columns": columns}))
        items.sort(key=lambda it: it[0])
        fields = [{**f, "required": False} for _, f in items]
        steps.append({"title": f"صفحه {n}", "fields": fields})
    if not steps:
        steps = [dict(EMPTY_SCHEMA["steps"][0])]
    return title, validate_schema({"steps": steps})


def start_import(actor: Person, data: bytes, original_name: str, title: str = "") -> FormImport:
    _need_builder(actor)
    with transaction.atomic():
        source = store_upload(
            owner=actor,
            data=data,
            kind=FileKind.PDF_SOURCE,
            purpose="form_source",
            original_name=original_name,
        )
        form = Form(
            title=(title.strip() or "فرم تازه (از فایل)")[:200],
            status=FormStatus.DRAFT,
            needs_review=True,
            created_by=actor,
        )
        refresh_search(form)
        form.save()
        FormFlow.objects.create(form=form)
        FormVersion.objects.create(
            form=form, version_no=1, schema=EMPTY_SCHEMA, source_file=source, from_import=True
        )
        job = FormImport.objects.create(form=form, source_file=source, created_by=actor)
        log_event("form.import.started", actor=actor, obj=form, after={"file": source.pk})
        transaction.on_commit(lambda: _queue(job.pk))
    return job


def _queue(job_id: int) -> None:
    from forms.tasks import process_import

    process_import.delay(job_id)


def _limits(cpu: int, mem: int) -> Any:
    """POSIX rlimits applied in the child before exec (values are read before the fork)."""
    if sys.platform == "win32":  # Windows has no resource module: the timeout still applies
        return None

    def apply() -> None:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))

    return apply


def run_worker(data: bytes, workdir: Path) -> dict[str, Any]:
    src = workdir / "input.bin"
    src.write_bytes(data)
    out = workdir / "out"
    out.mkdir()
    cpu = get_int("forms.import_timeout_seconds")
    mem = get_int("forms.import_memory_mb") * 1024 * 1024
    try:
        subprocess.run(  # noqa: S603
            [sys.executable, "-I", str(WORKER), str(src), str(out)],
            cwd=workdir,
            # no secrets in the child: only what is needed to find tesseract and start Python
            env={k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TESSDATA_PREFIX") if k in os.environ},
            timeout=cpu + 10,
            preexec_fn=_limits(cpu, mem),
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    result_file = out / "result.json"
    if not result_file.exists():
        return {"error": "crashed"}
    result: dict[str, Any] = json.loads(result_file.read_text(encoding="utf-8"))
    result["_dir"] = str(out)
    return result


def process(job: FormImport) -> FormImport:
    """Run the sandboxed worker and write the draft. Called by the Celery task (system context)."""
    if job.status != ImportStatus.PENDING:
        return job
    with default_storage.open(job.source_file.storage_path, "rb") as fh:
        data = fh.read()
    with tempfile.TemporaryDirectory(prefix="kh-import-") as tmp:
        result = run_worker(data, Path(tmp))
        with transaction.atomic():
            job = FormImport.objects.select_for_update().get(pk=job.pk)
            if "error" in result:
                job.status, job.error = ImportStatus.FAILED, "فایل خوانده نشد؛ فرم را دستی بسازید."
                job.save(update_fields=["status", "error", "updated_at"])
                log_event("form.import.failed", obj=job.form, after={"reason": str(result["error"])[:40]})
                return job
            previews = []
            for page in result.get("pages", []):
                png = Path(result["_dir"]) / page["image"]
                if png.exists():
                    record = store_upload(
                        owner=job.created_by,
                        data=png.read_bytes(),
                        kind=FileKind.PDF_SOURCE,
                        purpose="form_preview",
                        original_name=png.name,
                    )
                    previews.append(record.pk)
            title, schema = build_schema(result)
            draft = job.form.versions.get(version_no=1)
            if draft.published_at is None and draft.edited_at is None:  # never overwrite admin edits
                draft.schema = schema
                draft.save(update_fields=["schema"])
            form = job.form
            if title and form.title.startswith("فرم تازه"):
                form.title = title
                refresh_search(form)
                form.save(update_fields=["title", "search_text", "updated_at"])
            job.status = ImportStatus.DONE
            job.method = str(result.get("method", ""))[:10]
            job.pages = int(result.get("total_pages", len(previews)))
            job.page_files = previews
            job.found_fields = field_count(schema)
            job.save()
            log_event(
                "form.import.done",
                obj=form,
                after={"method": job.method, "pages": job.pages, "fields": job.found_fields},
            )
    return job
