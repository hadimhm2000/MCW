"""Filling a form, signing it and the approval path (map 11.4, 11.5).

Submission states (explicit table): draft -> signed -> in_review -> approved | rejected; draft -> cancelled.
Signing and sending happen in one transaction from the signature popup («تأیید و ارسال برای ...»).
After signing the submission is locked: the service refuses changes and a DB trigger refuses any
UPDATE of the answers, version, signer or fingerprint of a locked row (so no API can change it).

Approval path: the requester first gets "send to my direct upstream"; «نه» opens the form's allowed
list (the upstream chain plus the posts/people of the first flow step). Further flow steps follow in
order. Each step is «تأیید» (approve/reject) or «دیدم» (seen). Notifications never carry content.
Delays are followed by the generic escalation engine (source "form_step_pending").
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.activity import log_event
from core.jalali import parse_user_date
from core.models import StoredFile
from core.notifications import notify
from core.rls import system_context
from forms import signing
from forms.builder import _condition_met
from forms.library import FormError, can_open
from forms.models import (
    Form,
    FormFlow,
    StepDecision,
    Submission,
    SubmissionStatus,
    SubmissionStep,
)
from identity.models import Person
from org.access import acting_positions
from org.models import Position
from work import routing

TRANSITIONS: dict[str, set[str]] = {
    SubmissionStatus.DRAFT: {SubmissionStatus.SIGNED, SubmissionStatus.CANCELLED},
    SubmissionStatus.SIGNED: {SubmissionStatus.IN_REVIEW},
    SubmissionStatus.IN_REVIEW: {SubmissionStatus.APPROVED, SubmissionStatus.REJECTED},
    SubmissionStatus.APPROVED: set(),
    SubmissionStatus.REJECTED: set(),
    SubmissionStatus.CANCELLED: set(),
}
FILE_TYPES = {"photo", "video", "voice", "file", "signature"}
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
LOCKED = "این فرم امضا و قفل شده است و دیگر قابل تغییر نیست."


def _move(sub: Submission, to: str) -> None:
    if to not in TRANSITIONS[sub.status]:
        raise FormError("این تغییر وضعیت مجاز نیست.")
    sub.status = to


def schema_of(sub: Submission) -> dict[str, Any]:
    return dict(sub.form_version.schema)


def fields_of(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for step in schema.get("steps", []) for f in step.get("fields", [])]


# --- filling -------------------------------------------------------------------------------------


def start(person: Person, form: Form, client_uuid: uuid.UUID | None = None) -> Submission:
    """Open a draft on the form's current version (idempotent on client_uuid)."""
    if client_uuid is not None:
        old = Submission.objects.filter(client_uuid=client_uuid).first()
        if old is not None:
            if old.submitter_id != person.pk:
                raise FormError("این شناسه قبلاً استفاده شده است.")
            return old
    if not can_open(person, form) or form.current_version_id is None:
        raise FormError("این فرم برای شما در دسترس نیست.")
    with transaction.atomic():
        sub = Submission.objects.create(
            form_version_id=form.current_version_id,
            submitter=person,
            client_uuid=client_uuid or uuid.uuid4(),
        )
        log_event("submission.started", actor=person, obj=sub, after={"form": form.pk})
    return sub


def open_draft(person: Person, form: Form) -> Submission:
    """The person's latest draft of this form's current version, or a new one."""
    draft = (
        Submission.objects.filter(
            submitter=person, form_version_id=form.current_version_id, status=SubmissionStatus.DRAFT
        )
        .order_by("-id")
        .first()
    )
    return draft or start(person, form)


def _clean_value(field: dict[str, Any], raw: Any, person: Person) -> Any:
    ftype = field["type"]
    if raw in (None, "", []):
        return None
    if ftype == "text":
        return str(raw)[:2000]
    if ftype == "number":
        try:
            return float(str(raw).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٫", "0123456789.")))
        except ValueError as exc:
            raise FormError(f"«{field['label']}» باید عدد باشد.") from exc
    if ftype == "date":
        try:
            day = parse_user_date(str(raw))
        except ValueError as exc:
            raise FormError(f"«{field['label']}»: {exc}") from exc
        if field.get("min_today") and day < timezone.localdate():
            raise FormError(f"«{field['label']}» نمی‌تواند پیش از امروز باشد.")
        return day.isoformat()
    if ftype == "time":
        text = str(raw).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        match = TIME_RE.match(text)
        if not match:
            raise FormError(f"«{field['label']}» را به شکل ۰۸:۳۰ وارد کنید.")
        return time(int(match[1]), int(match[2])).strftime("%H:%M")
    if ftype == "choice":
        if str(raw) not in field.get("options", []):
            raise FormError(f"گزینه «{field['label']}» نامعتبر است.")
        return str(raw)
    if ftype == "multichoice":
        values = raw if isinstance(raw, list) else [raw]
        if not set(map(str, values)) <= set(field.get("options", [])):
            raise FormError(f"گزینه «{field['label']}» نامعتبر است.")
        return [str(v) for v in values]
    if ftype == "checkbox":
        return raw in (True, "1", "on", "true", 1)
    if ftype == "table":
        if not isinstance(raw, list):
            raise FormError(f"جدول «{field['label']}» نامعتبر است.")
        width = len(field.get("columns", []))
        rows = [[str(c)[:300] for c in row][:width] for row in raw[:50] if isinstance(row, list)]
        return [row for row in rows if any(c.strip() for c in row)] or None
    if ftype in FILE_TYPES:
        file_id = int(raw) if str(raw).isdigit() else 0
        if not StoredFile.objects.filter(pk=file_id, owner=person, deleted_at__isnull=True).exists():
            raise FormError(f"فایل «{field['label']}» پیدا نشد.")
        return file_id
    if ftype == "person":
        pid = int(raw) if str(raw).isdigit() else 0
        with system_context():
            if not Person.objects.filter(pk=pid, deleted_at__isnull=True).exists():
                raise FormError(f"«{field['label']}» را از فهرست انتخاب کنید.")
        return pid
    return None


def save_answers(person: Person, sub: Submission, answers: dict[str, Any]) -> Submission:
    """Autosave (partial). Only the filler, only while it is an unlocked draft."""
    if sub.submitter_id != person.pk:
        raise FormError("فقط پرکننده فرم می‌تواند آن را تغییر دهد.")
    with transaction.atomic():
        sub = Submission.objects.select_for_update().select_related("form_version").get(pk=sub.pk)
        if sub.locked or sub.status != SubmissionStatus.DRAFT:
            raise FormError(LOCKED)
        by_key = {f["key"]: f for f in fields_of(schema_of(sub))}
        data = dict(sub.data)
        changed = []
        for key, raw in answers.items():
            if key in by_key:
                value = _clean_value(by_key[key], raw, person)
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value
                changed.append(key)
        _day_counts(by_key, data)
        sub.data = data
        sub.save(update_fields=["data", "updated_at"])
        _link_files(sub, person, [data[k] for k in changed if k in data and by_key[k]["type"] in FILE_TYPES])
        # the answers themselves are not logged (they may be personal); only which keys changed
        log_event("submission.saved", actor=person, obj=sub, after={"keys": sorted(changed)})
    return sub


def _day_counts(by_key: dict[str, dict[str, Any]], data: dict[str, Any]) -> None:
    """Number fields with days_between hold the day count of two dates (both days counted)."""
    for key, field in by_key.items():
        between = field.get("days_between")
        if field["type"] != "number" or not between:
            continue
        start, end = (data.get(k) for k in between)
        if not start or not end:
            data.pop(key, None)
            continue
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        if days < 1:
            label = by_key.get(between[1], {}).get("label", "")
            raise FormError(f"«{label}» نمی‌تواند پیش از تاریخ شروع باشد.")
        data[key] = float(days)


def _link_files(sub: Submission, person: Person, file_ids: list[int]) -> None:
    """Media of a form are readable by whoever may read the form (see forms.access)."""
    from work.models import Attachment

    with system_context():
        for file_id in file_ids:
            Attachment.objects.get_or_create(
                owner_type="forms.submission", owner_id=sub.pk, file_id=file_id, defaults={"added_by": person}
            )


def missing_required(sub: Submission) -> list[str]:
    out = []
    for field in fields_of(schema_of(sub)):
        cond = field.get("show_if")
        if cond and not _condition_met(cond, sub.data):
            continue
        if field.get("required") and sub.data.get(field["key"]) in (None, "", [], False):
            out.append(field["label"])
    return out


def visible_data(sub: Submission) -> dict[str, Any]:
    """Answers of fields that are shown (hidden conditional answers are not signed)."""
    keep = {}
    for field in fields_of(schema_of(sub)):
        cond = field.get("show_if")
        if cond and not _condition_met(cond, sub.data):
            continue
        if field["key"] in sub.data:
            keep[field["key"]] = sub.data[field["key"]]
    return keep


def fingerprint_payload(sub: Submission) -> dict[str, Any]:
    return {
        "form": sub.form_version.form_id,
        "version": sub.form_version.version_no,
        "version_id": sub.form_version_id,
        "submitter": sub.submitter_id,
        "submission": str(sub.client_uuid),
        "data": sub.data,
    }


def compute_hash(sub: Submission) -> str:
    return signing.content_hash(fingerprint_payload(sub))


def verify(sub: Submission) -> bool:
    """True when the stored fingerprint still matches the content."""
    return bool(sub.content_hash) and compute_hash(sub) == sub.content_hash


# --- recipients ----------------------------------------------------------------------------------


@dataclass
class Recipient:
    key: str  # "direct", "pos:<id>" or "person:<id>"
    label: str
    approver: routing.Approver


def _label(approver: routing.Approver) -> str:
    if approver.person is not None:
        return approver.person.full_name
    if approver.position is None:
        return ""
    people = approver.people
    name = people[0].full_name if people else "—"
    return f"{name} ({approver.position.title})"


def direct_recipient(person: Person) -> Recipient | None:
    with system_context():
        approver = routing.supervisor_of(person)
        if not approver.people:
            return None
        return Recipient("direct", _label(approver), approver)


def allowed_recipients(person: Person, form: Form) -> list[Recipient]:
    """The searchable list after «نه»: the upstream chain and the posts/people of the first flow step."""
    out: list[Recipient] = []
    seen: set[str] = set()
    with system_context():
        row = routing.primary_row(person)
        pos = row.position.parent_position if row else None
        while pos is not None:
            key = f"pos:{pos.pk}"
            approver = routing.Approver(pos, None)
            if key not in seen and approver.people:
                out.append(Recipient(key, _label(approver), approver))
                seen.add(key)
            pos = pos.parent_position
        flow = FormFlow.objects.filter(form=form).first()
        first = flow.steps[0] if flow and flow.steps else {}
        for pid in first.get("positions", []):
            position = Position.objects.filter(pk=pid, status="active").first()
            key = f"pos:{pid}"
            if position is not None and key not in seen:
                approver = routing.Approver(position, None)
                if approver.people:
                    out.append(Recipient(key, _label(approver), approver))
                    seen.add(key)
        for pid in first.get("people", []):
            target = Person.objects.filter(pk=pid, deleted_at__isnull=True).first()
            key = f"person:{pid}"
            if target is not None and key not in seen:
                out.append(Recipient(key, target.full_name, routing.Approver(None, target)))
                seen.add(key)
    return [r for r in out if not (r.approver.person and r.approver.person.pk == person.pk)]


def resolve_recipient(person: Person, form: Form, key: str) -> Recipient:
    if key == "direct":
        direct = direct_recipient(person)
        if direct is None:
            raise FormError("بالادست مستقیمی برای شما ثبت نشده است؛ از فهرست انتخاب کنید.")
        return direct
    for r in allowed_recipients(person, form):
        if r.key == key:
            return r
    raise FormError("این گیرنده برای این فرم مجاز نیست.")


# --- sign and send -------------------------------------------------------------------------------


def _due() -> Any:
    from core.config import get_dict

    minutes = int(get_dict("escalation.approval").get("next_superior_minutes", 0) or 0)
    return timezone.now() + timedelta(minutes=minutes) if minutes else None


def _open_step(sub: Submission, step_no: int, mode: str, approver: routing.Approver) -> SubmissionStep:
    with system_context():
        step = SubmissionStep.objects.create(
            submission=sub,
            step_no=step_no,
            mode=mode if mode in ("approve", "seen") else "approve",
            approver=approver.person,
            approver_position=approver.position,
            due_at=_due(),
        )
        for target in approver.people:
            notify(target, "form.received", ref=sub, ref_type="forms.submission", ref_id=sub.pk)
    log_event(
        "submission.step.opened",
        obj=sub,
        after={"step": step_no, "mode": step.mode, "position": approver.position and approver.position.pk},
    )
    return step


def sign_and_send(
    person: Person, sub: Submission, *, recipient: str, image: str, pin: str, device: str = ""
) -> Submission:
    """The requester always signs. PIN re-check, ink check, lock, fingerprint, first step."""
    if sub.submitter_id != person.pk:
        raise FormError("فقط پرکننده فرم می‌تواند آن را امضا کند.")
    if sub.locked or sub.status != SubmissionStatus.DRAFT:
        raise FormError(LOCKED)
    signing.check_image(image)  # cheap checks first: an empty drawing does not cost a PIN attempt
    # outside the main transaction, so a wrong PIN is counted even though the signing is refused
    signing.confirm_pin(person, pin)
    with transaction.atomic():
        sub = Submission.objects.select_for_update().select_related("form_version__form").get(pk=sub.pk)
        if sub.locked or sub.status != SubmissionStatus.DRAFT:
            raise FormError(LOCKED)
        missing = missing_required(sub)
        if missing:
            raise FormError("این موارد را پر کنید: " + "، ".join(missing))
        form = sub.form_version.form
        target = resolve_recipient(person, form, recipient)
        sub.data = visible_data(sub)
        digest = compute_hash(sub)
        sig = signing.store_signature(person, "submission", sub.pk, image, device, digest)
        _move(sub, SubmissionStatus.SIGNED)
        sub.locked, sub.signed_at, sub.content_hash = True, sig.signed_at, digest
        sub.number = sub.number or f"{sub.pk}"
        sub.save()
        log_event(
            "submission.signed",
            actor=person,
            obj=sub,
            after={"status": sub.status, "content_hash": digest, "signature": sig.pk},
        )
        _move(sub, SubmissionStatus.IN_REVIEW)
        flow = FormFlow.objects.filter(form=form).first()
        first_mode = flow.steps[0].get("mode", "approve") if flow and flow.steps else "approve"
        sub.current_step = 0
        sub.save(update_fields=["status", "current_step", "updated_at"])
        _open_step(sub, 0, first_mode, target.approver)
        log_event("submission.sent", actor=person, obj=sub, after={"status": sub.status, "to": target.key})
    return sub


# --- decisions -----------------------------------------------------------------------------------


def acts_on(person: Person, step: SubmissionStep) -> bool:
    if step.approver_id == person.pk:
        return True
    if step.approver_position_id is None:
        return False
    return any(p.pk == step.approver_position_id for p in acting_positions(person))


def pending_for(person: Person) -> list[SubmissionStep]:
    positions = [p.pk for p in acting_positions(person)]
    with system_context():
        rows = (
            SubmissionStep.objects.filter(decision=StepDecision.PENDING)
            .filter(submission__status=SubmissionStatus.IN_REVIEW)
            .select_related("submission__form_version__form", "submission__submitter")
            .order_by("created_at")
        )
        return [s for s in rows if s.approver_id == person.pk or s.approver_position_id in positions]


def _next_flow_step(form: Form, step_no: int) -> dict[str, Any] | None:
    flow = FormFlow.objects.filter(form=form).first()
    steps = flow.steps if flow else []
    return steps[step_no] if step_no < len(steps) else None


def _approver_of(entry: dict[str, Any]) -> routing.Approver | None:
    with system_context():
        for pid in entry.get("positions", []):
            position = Position.objects.filter(pk=pid, status="active").first()
            if position is not None and routing.Approver(position, None).people:
                return routing.Approver(position, None)
        for pid in entry.get("people", []):
            target = Person.objects.filter(pk=pid, deleted_at__isnull=True).first()
            if target is not None:
                return routing.Approver(None, target)
    return None


def decide(
    person: Person,
    step: SubmissionStep,
    decision: str,
    *,
    comment: str = "",
    image: str = "",
    pin: str = "",
    device: str = "",
) -> SubmissionStep:
    """«دیدم» (seen), «تأیید» (approved) or «رد با توضیح» (rejected)."""
    if decision not in (StepDecision.SEEN, StepDecision.APPROVED, StepDecision.REJECTED):
        raise FormError("تصمیم نامعتبر است.")
    with system_context():
        needs_signature = (
            decision == StepDecision.APPROVED
            and step.mode != "seen"
            and Form.objects.filter(
                versions__submissions__steps=step, requires_approver_signature=True
            ).exists()
        )
    if needs_signature:
        if not acts_on(person, step):
            raise FormError("این فرم منتظر تصمیم شما نیست.")
        signing.check_image(image)
        signing.confirm_pin(person, pin)  # counted even if the decision is refused later
    with transaction.atomic(), system_context():
        step = SubmissionStep.objects.select_for_update().get(pk=step.pk)
        sub = (
            Submission.objects.select_for_update()
            .select_related("form_version__form", "submitter")
            .get(pk=step.submission_id)
        )
        if not acts_on(person, step):
            raise FormError("این فرم منتظر تصمیم شما نیست.")
        if sub.status != SubmissionStatus.IN_REVIEW or step.decision != StepDecision.PENDING:
            raise FormError("برای این فرم قبلاً تصمیم گرفته شده است.")
        form = sub.form_version.form
        now = timezone.now()
        if decision == StepDecision.SEEN:
            if step.seen_at is None:
                step.seen_at = now
                step.save(update_fields=["seen_at", "updated_at"])
                log_event("submission.step.seen", actor=person, obj=sub, after={"step": step.step_no})
                notify(sub.submitter, "form.seen", ref=sub, ref_type="forms.submission", ref_id=sub.pk)
            if step.mode != "seen":
                return step  # on an approval step «دیدم» only records that it was opened
            decision_done: str = StepDecision.SEEN
        elif step.mode == "seen" and decision != StepDecision.SEEN:
            raise FormError("این مرحله فقط «دیدم» دارد.")
        else:
            decision_done = decision
        if decision_done == StepDecision.REJECTED and not comment.strip():
            raise FormError("برای رد، توضیح بنویسید.")
        if decision_done == StepDecision.APPROVED and needs_signature:
            sig = signing.store_signature(person, "step", step.pk, image, device, sub.content_hash)
            step.signature = sig
        step.decision = decision_done
        step.comment = comment.strip()[:1000]
        step.decided_at, step.decided_by = now, person
        step.seen_at = step.seen_at or now
        step.save()
        log_event(
            "submission.step.decided",
            actor=person,
            obj=sub,
            after={"step": step.step_no, "decision": decision_done},
        )
        if decision_done == StepDecision.REJECTED:
            _move(sub, SubmissionStatus.REJECTED)
            sub.save(update_fields=["status", "updated_at"])
            log_event("submission.rejected", actor=person, obj=sub, after={"status": sub.status})
            notify(sub.submitter, "form.rejected", ref=sub, ref_type="forms.submission", ref_id=sub.pk)
            return step
        entry = _next_flow_step(form, step.step_no + 1)
        approver = _approver_of(entry) if entry else None
        if entry is not None and approver is not None:
            sub.current_step = step.step_no + 1
            sub.save(update_fields=["current_step", "updated_at"])
            _open_step(sub, sub.current_step, entry.get("mode", "approve"), approver)
            notify(sub.submitter, "form.next_step", ref=sub, ref_type="forms.submission", ref_id=sub.pk)
        else:
            _move(sub, SubmissionStatus.APPROVED)
            sub.save(update_fields=["status", "updated_at"])
            log_event("submission.approved", actor=person, obj=sub, after={"status": sub.status})
            notify(sub.submitter, "form.approved", ref=sub, ref_type="forms.submission", ref_id=sub.pk)
    return step


def cancel(person: Person, sub: Submission) -> Submission:
    if sub.submitter_id != person.pk:
        raise FormError("فقط پرکننده فرم می‌تواند آن را لغو کند.")
    with transaction.atomic():
        sub = Submission.objects.select_for_update().get(pk=sub.pk)
        _move(sub, SubmissionStatus.CANCELLED)
        sub.save(update_fields=["status", "updated_at"])
        log_event("submission.cancelled", actor=person, obj=sub, after={"status": sub.status})
    return sub


def mine(person: Person) -> list[Submission]:
    return list(
        Submission.objects.filter(submitter=person)
        .exclude(status=SubmissionStatus.CANCELLED)
        .select_related("form_version__form")
        .order_by("-updated_at")[:100]
    )


def requested_of(person: Person, limit: int = 200) -> list[SubmissionStep]:
    """«فرم‌های درخواست‌شده»: forms sent to this person (or to a post they hold or act for),
    waiting ones and the ones they already approved, rejected or saw. One row per form, newest first."""
    positions = [p.pk for p in acting_positions(person)]
    with system_context():
        rows = (
            SubmissionStep.objects.filter(
                Q(approver=person) | Q(decided_by=person) | Q(approver_position_id__in=positions)
            )
            .exclude(submission__status__in=[SubmissionStatus.DRAFT, SubmissionStatus.CANCELLED])
            .select_related("submission__form_version__form", "submission__submitter")
            .order_by("-created_at")[: limit * 2]
        )
        seen: set[int] = set()
        out: list[SubmissionStep] = []
        for step in rows:
            if step.submission_id in seen:
                continue
            seen.add(step.submission_id)
            out.append(step)
        return out[:limit]
