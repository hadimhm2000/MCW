"""Filling, signing and deciding on forms (map 11.4, 11.5). Logic lives in forms.submissions."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from django.contrib import messages as flash
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.permissions import require_login, require_permission
from core.recordviews import SUBMISSION as SUBMISSION_VIEW
from core.recordviews import record_view
from core.rls import system_context
from forms import builder, submissions
from forms.library import FormError
from forms.models import Signature, StepDecision, Submission, SubmissionStatus, SubmissionStep
from forms.views import _visible_form
from identity.models import Person
from work.views import header_context

ACTIONS = {"seen": StepDecision.SEEN, "approve": StepDecision.APPROVED, "reject": StepDecision.REJECTED}


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


def _not_found(request: HttpRequest) -> HttpResponse:
    return render(request, "chat/not_found.html", {"nav": "tasks"}, status=404)


def _submission(sub_id: int) -> Submission | None:
    # RLS decides: the filler, the approvers (person or acting post) and the upstream chain
    return Submission.objects.select_related("form_version__form", "submitter").filter(pk=sub_id).first()


def _answers_from_post(request: HttpRequest, sub: Submission) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for field in submissions.fields_of(submissions.schema_of(sub)):
        key = field["key"]
        if field["type"] == "multichoice":
            if f"present_{key}" in request.POST:
                answers[key] = request.POST.getlist(key)
        elif field["type"] == "checkbox":
            if f"present_{key}" in request.POST:
                answers[key] = request.POST.get(key) == "1"
        elif field["type"] == "table":
            if f"present_{key}" in request.POST:
                width = len(field.get("columns", []))
                cells = request.POST.getlist(key)
                answers[key] = [cells[i : i + width] for i in range(0, len(cells), width)] if width else []
        elif key in request.POST:
            answers[key] = request.POST.get(key, "")
    return answers


@require_permission("form.fill")
@require_GET
def fill_start(request: HttpRequest, form_id: int) -> HttpResponse:
    person = _person(request)
    form = _visible_form(person, form_id)
    if form is None:
        return _not_found(request)
    try:
        sub = submissions.open_draft(person, form)
    except FormError:
        return _not_found(request)
    return redirect("submission_page", sub_id=sub.pk)


def _display(field: dict[str, Any], value: Any) -> Any:
    if value is None:
        return ""
    if field["type"] == "date":
        import jdatetime

        try:
            return jdatetime.date.fromgregorian(date=date.fromisoformat(str(value))).strftime("%Y/%m/%d")
        except ValueError:
            return ""
    if field["type"] == "person":
        from chat.services import directory

        target = directory([int(value)]).get(int(value))
        return target.full_name if target else ""
    return value


def _fill_context(person: Person, sub: Submission, page: int) -> dict[str, Any]:
    schema = submissions.schema_of(sub)
    steps = schema.get("steps", [])
    page = max(1, min(page, len(steps) or 1))
    form = sub.form_version.form
    step: dict[str, Any] = steps[page - 1] if steps else {"title": "", "fields": []}
    fields = []
    for field in step.get("fields", []):
        value = sub.data.get(field["key"])
        rows = value if field["type"] == "table" and isinstance(value, list) else []
        fields.append(
            {
                "f": field,
                "value": value,
                "shown": _display(field, value),
                "rows": [*rows, *[[""] * len(field.get("columns", []))] * 3],
            }
        )
    return {
        "sub": sub,
        "form": form,
        "step": step,
        "fields": fields,
        "page": page,
        "pages": len(steps),
        "last": page >= len(steps),
        "missing": submissions.missing_required(sub),
        "direct": submissions.direct_recipient(person),
        "allowed": submissions.allowed_recipients(person, form),
    }


def _read_context(person: Person, sub: Submission) -> dict[str, Any]:
    with system_context():
        steps = list(
            SubmissionStep.objects.filter(submission=sub)
            .select_related("approver", "approver_position", "decided_by")
            .order_by("step_no", "id")
        )
        signature = Signature.objects.filter(target_type="submission", target_id=sub.pk).first()
    mine = [s for s in steps if s.decision == StepDecision.PENDING and submissions.acts_on(person, s)]
    return {
        "sub": sub,
        "form": sub.form_version.form,
        "rows": builder.render_rows(sub.form_version.schema, sub.data),
        "steps": steps,
        "my_step": mine[0] if mine and sub.status == SubmissionStatus.IN_REVIEW else None,
        "signature": signature,
        "verified": submissions.verify(sub),
        "is_mine": sub.submitter_id == person.pk,
        **_print_context(person, sub),
    }


def _print_context(person: Person, sub: Submission) -> dict[str, Any]:
    from forms import printing
    from forms.models import Letterhead

    if not printing.can_print(person, "submission", sub.pk):
        return {"can_print": False}
    with system_context():
        heads = list(Letterhead.objects.filter(active=True).order_by("-is_default", "name"))
    return {"can_print": True, "letterheads": heads}


@require_login
@require_GET
def submission_page(request: HttpRequest, sub_id: int) -> HttpResponse:
    person = _person(request)
    sub = _submission(sub_id)
    if sub is None:
        return _not_found(request)
    base = {"nav": "tasks", **header_context(person)}
    if sub.status == SubmissionStatus.DRAFT:
        if sub.submitter_id != person.pk:
            return _not_found(request)
        page = int(request.GET.get("page", "1") or 1) if request.GET.get("page", "1").isdigit() else 1
        return render(request, "forms/fill.html", {**_fill_context(person, sub, page), **base})
    if sub.submitter_id != person.pk:  # «هر مشاهده و دانلود ثبت می‌شود» (11.7)
        record_view(person, SUBMISSION_VIEW, sub.pk)
    context = _read_context(person, sub)
    step = context["my_step"]
    if step is not None and step.mode != "seen" and step.seen_at is None:
        # On an approval step, opening the form is «دیدم» (like a letter). A separate «دیدم» button
        # next to «تأیید» was taken for the approval, and the form stayed «در انتظار» for its sender.
        submissions.decide(person, step, StepDecision.SEEN)
        with system_context():
            step.refresh_from_db()
    return render(request, "forms/submission.html", {**context, **base})


@require_permission("form.fill")
@require_POST
def submission_save(request: HttpRequest, sub_id: int) -> HttpResponse:
    """Autosave of one page (HTMX on change) and the «بعدی» / «قبلی» buttons."""
    person = _person(request)
    sub = _submission(sub_id)
    if sub is None or sub.submitter_id != person.pk:
        return _not_found(request)
    error = ""
    try:
        submissions.save_answers(person, sub, _answers_from_post(request, sub))
    except FormError as exc:
        error = str(exc)
    if request.headers.get("HX-Request"):
        sub.refresh_from_db(fields=["data"])
        return render(
            request,
            "forms/_saved.html",
            {
                "error": error,
                "missing": submissions.missing_required(sub),
                "oob": request.POST.get("kh_last") == "1",
            },
        )
    if error:
        flash.error(request, error)
    go = request.POST.get("go", "")
    page = int(go) if go.isdigit() and not error else int(request.POST.get("page", "1") or 1)
    return redirect(f"/forms/s/{sub.pk}/?page={page}")


@require_permission("form.fill")
@require_POST
def submission_sign(request: HttpRequest, sub_id: int) -> HttpResponse:
    person = _person(request)
    sub = _submission(sub_id)
    if sub is None or sub.submitter_id != person.pk:
        return _not_found(request)
    try:
        submissions.sign_and_send(
            person,
            sub,
            recipient=request.POST.get("recipient", ""),
            image=request.POST.get("signature", ""),
            pin=request.POST.get("pin", ""),
            device=request.headers.get("User-Agent", "")[:200],
        )
        flash.success(request, "فرم امضا و ارسال شد.")
    except FormError as exc:
        flash.error(request, str(exc))
        return redirect(f"/forms/s/{sub.pk}/?page={request.POST.get('page', '1')}&sign=1")
    return redirect("submission_page", sub_id=sub.pk)


@require_permission("form.fill")
@require_POST
def submission_cancel(request: HttpRequest, sub_id: int) -> HttpResponse:
    person = _person(request)
    sub = _submission(sub_id)
    if sub is None:
        return _not_found(request)
    try:
        submissions.cancel(person, sub)
        flash.success(request, "فرم لغو شد.")
    except FormError as exc:
        flash.error(request, str(exc))
    return redirect("my_forms")


@require_login
@require_POST
def step_decide(request: HttpRequest, step_id: int, action: str) -> HttpResponse:
    person = _person(request)
    with system_context():
        step = SubmissionStep.objects.filter(pk=step_id).first()
    if step is None or action not in ACTIONS or not submissions.acts_on(person, step):
        return _not_found(request)
    try:
        submissions.decide(
            person,
            step,
            ACTIONS[action],
            comment=request.POST.get("comment", ""),
            image=request.POST.get("signature", ""),
            pin=request.POST.get("pin", ""),
            device=request.headers.get("User-Agent", "")[:200],
        )
        flash.success(request, "ثبت شد.")
    except FormError as exc:
        flash.error(request, str(exc))
    return redirect("submission_page", sub_id=step.submission_id)


@require_login
@require_GET
def my_forms(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    tab = "requested" if request.GET.get("tab") == "requested" else "mine"
    requested = submissions.requested_of(person)
    return render(
        request,
        "forms/mine.html",
        {
            "tab": tab,
            "mine": submissions.mine(person) if tab == "mine" else [],
            "requested": requested,
            "waiting_count": sum(
                1 for s in requested if s.decision == "pending" and s.submission.status == "in_review"
            ),
            "nav": "tasks",
            **header_context(person),
        },
    )


@require_login
@require_http_methods(["GET", "PATCH", "POST"])
def submission_api(request: HttpRequest, sub_id: int) -> JsonResponse:
    """JSON API: read a submission, or change the answers of an unlocked own draft (409 when locked)."""
    person = _person(request)
    sub = _submission(sub_id)
    if sub is None:
        return JsonResponse({"error": "پیدا نشد."}, status=404)
    if request.method == "GET":
        return JsonResponse(
            {
                "id": sub.pk,
                "status": sub.status,
                "locked": sub.locked,
                "version": sub.form_version.version_no,
                "content_hash": sub.content_hash,
                "data": sub.data,
            }
        )
    if sub.submitter_id != person.pk:
        return JsonResponse({"error": "فقط پرکننده فرم می‌تواند آن را تغییر دهد."}, status=403)
    if sub.locked:
        return JsonResponse({"error": submissions.LOCKED}, status=409)
    try:
        body = json.loads(request.body or b"{}")
        answers = body.get("answers") if isinstance(body, dict) else None
        if not isinstance(answers, dict):
            raise ValueError
        sub = submissions.save_answers(person, sub, answers)
    except FormError as exc:
        return JsonResponse({"error": str(exc)}, status=409 if str(exc) == submissions.LOCKED else 400)
    except ValueError:
        return JsonResponse({"error": "داده نامعتبر است."}, status=400)
    return JsonResponse({"id": sub.pk, "status": sub.status, "data": sub.data})
