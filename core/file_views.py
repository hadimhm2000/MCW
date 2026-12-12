"""File endpoints. Every one checks permissions; downloads go through short-lived signed URLs."""

from __future__ import annotations

from django.core import signing
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from core.files import FileRejectedError, can_read_file, signed_url, store_upload, unsign_token
from core.models import FileKind, StoredFile
from core.permissions import public, require_login
from core.rls import system_context
from org.access import can

# Who may upload which kind in phase 1 (other kinds come with their features).
UPLOAD_RULES: dict[str, str | None] = {
    FileKind.PHOTO: None,  # any logged-in person (e.g. own profile photo)
    FileKind.DOC: None,
    FileKind.VOICE: None,
    FileKind.VIDEO: None,
    FileKind.LOGO: "settings.manage",
    FileKind.SIGNATURE: None,
    FileKind.PDF_SOURCE: "forms.build",
}


@require_login
@require_POST
def upload(request: HttpRequest) -> JsonResponse:
    kind = request.POST.get("kind", "")
    if kind not in UPLOAD_RULES:
        return JsonResponse({"error": "نوع فایل نامعتبر است."}, status=400)
    needed = UPLOAD_RULES[kind]
    person = request.person  # type: ignore[attr-defined]
    if needed and not can(person, needed):
        return JsonResponse({"error": "شما به این بخش دسترسی ندارید."}, status=403)
    upload_file = request.FILES.get("file")
    if upload_file is None:
        return JsonResponse({"error": "فایلی ارسال نشد."}, status=400)
    try:
        record = store_upload(
            owner=person,
            data=upload_file.read(),
            kind=kind,
            purpose=request.POST.get("purpose", "")[:60],
            original_name=upload_file.name or "",
        )
    except FileRejectedError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"id": record.pk, "mime": record.mime, "size": record.size_bytes}, status=201)


@require_login
@require_GET
def download(request: HttpRequest, file_id: int) -> HttpResponse:
    """Checks permission, then redirects to a short-lived signed URL."""
    record = get_object_or_404(StoredFile, pk=file_id, deleted_at__isnull=True)
    if not can_read_file(request.person, record):  # type: ignore[attr-defined]
        raise Http404
    return HttpResponseRedirect(signed_url(record))


@public  # access is granted by the signed, expiring token itself
@require_GET
def signed_download(request: HttpRequest, token: str) -> FileResponse:
    try:
        file_id = unsign_token(token)
    except signing.BadSignature:
        raise Http404 from None
    with system_context():
        record = get_object_or_404(StoredFile, pk=file_id, deleted_at__isnull=True)
    response = FileResponse(default_storage.open(record.storage_path, "rb"), content_type=record.mime)
    response["Content-Disposition"] = "inline"
    response["Cache-Control"] = "private, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response
