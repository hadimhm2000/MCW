"""Official print, letterhead admin and the public QR verification page (map 11.6)."""

from __future__ import annotations

from typing import Any

from django.contrib import messages as flash
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from core.files import FileRejectedError, signed_url
from core.permissions import public, require_login, require_permission
from forms import letterheads, printing
from forms.library import FormError
from forms.models import Letterhead, PrintLog, PrintStatus
from identity.models import Person
from org.models import Unit
from work.views import header_context


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _base_url(request: HttpRequest) -> str:
    return request.build_absolute_uri("/")


# --- printing ------------------------------------------------------------------------------------


@require_permission("print.official")
@require_POST
def print_submission(request: HttpRequest, sub_id: int) -> HttpResponse:
    person = _person(request)
    lh = request.POST.get("letterhead", "")
    try:
        entry = printing.request_print(
            person,
            "submission",
            sub_id,
            base_url=_base_url(request),
            letterhead_id=int(lh) if lh.isdigit() else None,
        )
    except FormError as exc:
        flash.error(request, str(exc))
        return redirect("submission_page", sub_id=sub_id)
    return redirect("print_status", log_id=entry.pk)


@require_login
@require_POST
def print_api(request: HttpRequest, target_type: str, target_id: int) -> JsonResponse:
    """JSON API for official prints: refuses everybody without print.official (403)."""
    person = _person(request)
    try:
        entry = printing.request_print(person, target_type, target_id, base_url=_base_url(request))
    except FormError as exc:
        status = 403 if str(exc) == printing.NOT_ALLOWED else 400
        return JsonResponse({"error": str(exc)}, status=status)
    return JsonResponse({"id": entry.pk, "status": entry.status}, status=202)


def _own_print(request: HttpRequest, log_id: int) -> PrintLog:
    entry = PrintLog.objects.filter(pk=log_id, person=_person(request)).first()
    if entry is None:
        raise Http404
    return entry


@require_permission("print.official")
@require_GET
def print_status(request: HttpRequest, log_id: int) -> HttpResponse:
    person = _person(request)
    entry = _own_print(request, log_id)
    ctx = {"entry": entry, "nav": "tasks", **header_context(person)}
    if request.headers.get("HX-Request"):
        return render(request, "forms/_print_status.html", ctx)
    return render(request, "forms/print_status.html", ctx)


@require_permission("print.official")
@require_GET
def print_download(request: HttpRequest, log_id: int) -> HttpResponse:
    entry = _own_print(request, log_id)
    if entry.status != PrintStatus.DONE or entry.pdf_file is None:
        raise Http404
    printing.record_download(_person(request), entry)  # every download is audited
    return HttpResponseRedirect(signed_url(entry.pdf_file))


@public  # anyone who scans the QR; shows only «معتبر است» and minimal info
@require_GET
def verify(request: HttpRequest, token: str) -> HttpResponse:
    info = printing.verify_token(token) if len(token) < 100 else None
    return render(request, "forms/verify.html", {"info": info}, status=200 if info else 404)


# --- letterhead admin ----------------------------------------------------------------------------


def _form_fields(request: HttpRequest) -> dict[str, Any]:
    keys = (*letterheads.FIELD_KEYS, "top_mm", "bottom_mm")
    return {k: request.POST.get(k, "") for k in keys}


@require_permission("letterhead.manage")
def letterhead_list(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    rows = Letterhead.objects.filter(active=True).select_related("unit").order_by("-is_default", "name")
    return render(request, "forms/letterheads.html", {"rows": rows, "nav": "me", **header_context(person)})


@require_permission("letterhead.manage")
def letterhead_edit(request: HttpRequest, lh_id: int | None = None) -> HttpResponse:
    person = _person(request)
    lh = get_object_or_404(Letterhead, pk=lh_id, active=True) if lh_id else None
    if request.method == "POST":
        if request.POST.get("action") == "deactivate" and lh is not None:
            letterheads.deactivate(person, lh)
            flash.success(request, "سربرگ غیرفعال شد.")
            return redirect("letterhead_list")
        logo = request.FILES.get("logo")
        design = request.FILES.get("design")
        unit = request.POST.get("unit", "")
        try:
            lh = letterheads.save(
                person,
                letterhead=lh,
                name=request.POST.get("name", ""),
                fields=_form_fields(request),
                unit_id=int(unit) if unit.isdigit() else None,
                logo=logo.read() if logo else None,
                logo_name=(logo.name or "") if logo else "",
                is_default=bool(request.POST.get("is_default")),
                design=design.read() if design else None,
                design_name=(design.name or "") if design else "",
                remove_design=request.POST.get("remove_design") == "1",
            )
            flash.success(request, "ذخیره شد.")
            return redirect("letterhead_edit", lh_id=lh.pk)
        except (FormError, FileRejectedError) as exc:
            flash.error(request, str(exc))
    return render(
        request,
        "forms/letterhead_edit.html",
        {
            "lh": lh,
            "lh_fields": lh.fields if lh else {},
            "labels": letterheads.FIELD_LABELS,
            "units": Unit.objects.filter(status="active").order_by("name"),
            "nav": "me",
            **header_context(person),
        },
    )


@require_permission("letterhead.manage")
@require_POST
def letterhead_preview(request: HttpRequest) -> HttpResponse:
    """Live preview (HTMX on input): the header as it will look on paper."""
    return render(
        request,
        "forms/_letterhead_preview.html",
        {"name": request.POST.get("name", ""), "lh_fields": letterheads.clean_fields(_form_fields(request))},
    )
