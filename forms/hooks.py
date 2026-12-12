"""Registrations of the forms app: escalation source, offline handler, file access."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any


def _step_items(now: datetime) -> Iterable[Any]:
    from forms.models import StepDecision, SubmissionStatus, SubmissionStep
    from shift.escalation import Item
    from work import routing

    rows = SubmissionStep.objects.filter(
        decision=StepDecision.PENDING, submission__status=SubmissionStatus.IN_REVIEW
    ).select_related("submission", "approver", "approver_position")
    for step in rows:
        approver = routing.first_person(routing.Approver(step.approver_position, step.approver))
        yield Item(
            "forms.submission", step.submission_id, step.submission, step.created_at, approver, approver
        )


def _step_open_ids() -> set[int]:
    from forms.models import StepDecision, SubmissionStatus, SubmissionStep

    return set(
        SubmissionStep.objects.filter(
            decision=StepDecision.PENDING, submission__status=SubmissionStatus.IN_REVIEW
        ).values_list("submission_id", flat=True)
    )


def _source() -> Any:
    from shift.escalation import Source
    from shift.models import DelayKind

    return Source("forms.submission", DelayKind.APPROVAL_LATE, _step_items, _step_open_ids)


def _offline_save(person: Any, payload: dict[str, Any], client_uuid: Any) -> Any:
    """Offline answers. Every queued save is one operation (its own client_uuid); the draft itself is
    identified by payload["submission_uuid"], so replaying the queue never makes a second draft."""
    import uuid

    from core import offline
    from forms import submissions
    from forms.library import FormError
    from forms.models import Form

    form = Form.objects.filter(pk=int(str(payload.get("form", "0")) or 0)).first()
    try:
        if form is None:
            raise FormError("این فرم برای شما در دسترس نیست.")
        sub = submissions.start(person, form, uuid.UUID(str(payload.get("submission_uuid"))))
        if sub.locked:
            raise offline.Conflict(submissions.LOCKED)
        submissions.save_answers(person, sub, dict(payload.get("answers") or {}))
    except (FormError, ValueError) as exc:
        raise offline.Rejected(str(exc)) from exc
    return offline.OpResult("applied", "ذخیره شد", {"submission": sub.pk})


def register() -> None:
    from core import offline
    from core.configio import ExtraSection, register_section
    from forms import configsection, letterheads
    from forms.printing import register_target
    from shift.escalation import register_source

    register_source("form_step_pending", _source)
    offline.register("form_save", _offline_save)
    register_target("submission", _submission_printable, _submission_verify)
    register_section(
        "letterheads",
        ExtraSection(letterheads.validate_section, letterheads.run_section, letterheads.export_section),
    )
    register_section(
        "forms",
        ExtraSection(configsection.validate_section, configsection.run_section, configsection.export_section),
    )


# --- official print of a submission (step 3.9) ---------------------------------------------------


def _value_text(field: dict[str, Any], value: Any) -> Any:
    if field["type"] == "person" and str(value).isdigit():
        from chat.services import directory

        target = directory([int(value)]).get(int(value))
        return target.full_name if target else "—"
    if field["type"] in ("photo", "video", "voice", "file") and value not in ("", "—", None):
        return "پیوست دارد"
    if field["type"] == "signature" and value not in ("", "—", None):
        return "امضا شده"
    return value


def _submission_printable(person: Any, sub_id: int) -> Any:
    from django.db import connection

    from core.rls import current_person_id, system_context
    from forms import builder
    from forms.models import Signature, StepDecision, Submission, SubmissionStatus, SubmissionStep
    from forms.printing import Printable
    from work import routing

    if current_person_id() != person.pk:
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT kh_can_see_submission(%s)", [sub_id])
        row = cursor.fetchone()
    if not (row and row[0]):
        return None
    with system_context():
        sub = (
            Submission.objects.select_related("form_version__form", "submitter")
            .filter(pk=sub_id)
            .exclude(status__in=(SubmissionStatus.DRAFT, SubmissionStatus.CANCELLED))
            .first()
        )
        if sub is None:
            return None
        form = sub.form_version.form
        rows = []
        for r in builder.render_rows(sub.form_version.schema, sub.data):
            if "field" in r:
                r = {**r, "value": _value_text(r["field"], r["value"])}
            rows.append(r)
        signatures = []
        for sig in Signature.objects.filter(target_type="submission", target_id=sub.pk).select_related(
            "person", "image_file"
        ):
            signatures.append(
                {
                    "role": "درخواست‌دهنده",
                    "name": sig.person.full_name,
                    "at": sig.signed_at,
                    "image": _image_uri(sig.image_file),
                }
            )
        for step in SubmissionStep.objects.filter(submission=sub).exclude(decision=StepDecision.PENDING):
            decider = step.decided_by
            signatures.append(
                {
                    "role": StepDecision(step.decision).label,
                    "name": decider.full_name if decider else "",
                    "at": step.decided_at,
                    "image": _image_uri(step.signature.image_file) if step.signature else "",
                }
            )
        primary = routing.primary_row(sub.submitter)
        unit_id = form.owner_unit_id or (primary.position.unit_id if primary else None)
        return Printable(
            title=form.title,
            number=sub.number or str(sub.pk),
            date=sub.signed_at,
            unit_id=unit_id,
            person_name=sub.submitter.full_name,
            person_meta=" · ".join(
                x for x in (sub.submitter.employee_code, primary.position.title if primary else "") if x
            ),
            rows=rows,
            signatures=signatures,
            content_hash=sub.content_hash,
        )


def _image_uri(record: Any) -> str:
    import base64

    from django.core.files.storage import default_storage

    if record is None or record.deleted_at is not None:
        return ""
    with default_storage.open(record.storage_path, "rb") as fh:
        return f"data:{record.mime};base64,{base64.b64encode(fh.read()).decode()}"


def _submission_verify(sub_id: int) -> tuple[bool, str, str, Any]:
    from forms import submissions
    from forms.models import Submission, SubmissionStatus

    sub = Submission.objects.select_related("form_version__form").filter(pk=sub_id).first()
    if sub is None:
        return False, "", "", None
    valid = sub.status != SubmissionStatus.CANCELLED and submissions.verify(sub)
    return valid, sub.form_version.form.title, sub.number or str(sub.pk), sub.signed_at
