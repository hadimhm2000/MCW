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
    from shift.escalation import register_source

    register_source("form_step_pending", _source)
    offline.register("form_save", _offline_save)
