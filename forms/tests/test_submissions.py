"""Step 3.8: filling, signing (PIN + drawn signature), locking, fingerprint and the approval path."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from core import offline
from core.config import set_setting
from core.models import Notification
from core.tests.test_rls import as_app
from forms import signing, submissions
from forms.library import FormError, set_flow
from forms.models import (
    Signature,
    StepDecision,
    Submission,
    SubmissionStatus,
    SubmissionStep,
)
from identity.models import Credential
from identity.pins import hash_pin
from shift import escalation
from shift.models import DelayRecord

pytestmark = pytest.mark.django_db
PIN = "2580"


def ink(width: int = 300, height: int = 120, *, blank: bool = False, dot: bool = False) -> str:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if dot:
        draw.ellipse((150, 60, 154, 64), fill="black")
    elif not blank:
        draw.line([(20, 90), (80, 30), (140, 95), (200, 25), (270, 80)], fill="black", width=4)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def fw(forms_world: dict[str, Any]) -> dict[str, Any]:
    w = forms_world
    for key in ("worker", "worker2", "sup", "mgr"):
        Credential.objects.create(person=w[key], pin_hash=hash_pin(PIN))
    set_setting("escalation.approval", {"remind_minutes": 30, "next_superior_minutes": 120}, actor=None)
    return w


def filled(w: dict[str, Any], person_key: str = "worker") -> Submission:
    sub = submissions.start(w[person_key], w["leave"])
    return submissions.save_answers(
        w[person_key], sub, {"from_date": "۱۴۰۵/۰۹/۲۴", "days": "۳", "reason": "کار شخصی"}
    )


def send(w: dict[str, Any], sub: Submission, recipient: str = "direct") -> Submission:
    return submissions.sign_and_send(
        w["worker"], sub, recipient=recipient, image=ink(), pin=PIN, device="test"
    )


# --- filling -------------------------------------------------------------------------------------


def test_fill_pages_autosave_and_clean_values(fw, login_as) -> None:
    w = fw
    client = login_as(w["worker"])
    response = client.get(f"/forms/{w['leave'].pk}/fill/")
    sub = Submission.objects.get(submitter=w["worker"])
    assert response["Location"] == f"/forms/s/{sub.pk}/"
    assert client.get(f"/forms/{w['leave'].pk}/fill/")["Location"] == f"/forms/s/{sub.pk}/"  # same draft
    page = client.get(f"/forms/s/{sub.pk}/").content.decode()
    assert "از تاریخ" in page and "امضا و ارسال" in page and "مرحله ۱ از ۱" in page
    saved = client.post(
        f"/forms/s/{sub.pk}/save/", {"from_date": "۱۴۰۵/۰۹/۲۴", "days": "۳"}, HTTP_HX_REQUEST="true"
    )
    assert "ذخیره شد" in saved.content.decode()
    sub.refresh_from_db()
    assert sub.data == {"from_date": "2026-12-15", "days": 3.0}
    bad = client.post(f"/forms/s/{sub.pk}/save/", {"days": "سه"}, HTTP_HX_REQUEST="true")
    assert "باید عدد باشد" in bad.content.decode()
    # someone else cannot open or change the draft
    other = login_as(w["worker2"])
    assert other.get(f"/forms/s/{sub.pk}/").status_code == 404
    with pytest.raises(FormError):
        submissions.save_answers(w["worker2"], sub, {"days": "1"})


def test_offline_saves_are_idempotent(fw) -> None:
    w = fw
    sub_uuid = uuid.uuid4()
    op = uuid.uuid4()
    payload = {"form": w["leave"].pk, "submission_uuid": str(sub_uuid), "answers": {"days": "2"}}
    first, dup1 = offline.apply(w["worker"], op, "form_save", payload)
    again, dup2 = offline.apply(w["worker"], op, "form_save", payload)
    later, _ = offline.apply(w["worker"], uuid.uuid4(), "form_save", {**payload, "answers": {"reason": "x"}})
    assert first.status == again.status == later.status == "applied" and dup2 and not dup1
    sub = Submission.objects.get(client_uuid=sub_uuid)
    assert sub.data == {"days": 2.0, "reason": "x"}
    assert Submission.objects.filter(submitter=w["worker"]).count() == 1


# --- signature -----------------------------------------------------------------------------------


def test_empty_or_short_signature_and_wrong_pin_are_refused(fw) -> None:
    w = fw
    sub = filled(w)
    for image in (ink(blank=True), ink(dot=True), "", "data:image/png;base64,???"):
        with pytest.raises(FormError, match="خالی یا خیلی کوتاه"):
            submissions.sign_and_send(w["worker"], sub, recipient="direct", image=image, pin=PIN)
    with pytest.raises(FormError, match="PIN"):
        submissions.sign_and_send(w["worker"], sub, recipient="direct", image=ink(), pin="9999")
    assert Credential.objects.get(person=w["worker"]).failed_count == 1  # counted like a login failure
    sub.refresh_from_db()
    assert not sub.locked and sub.status == SubmissionStatus.DRAFT and not Signature.objects.exists()


def test_required_fields_block_signing(fw) -> None:
    w = fw
    sub = submissions.start(w["worker"], w["leave"])
    with pytest.raises(FormError, match="از تاریخ"):
        send(w, sub)


def test_sign_locks_form_and_stores_fingerprint(fw, login_as) -> None:
    w = fw
    sub = send(w, filled(w))
    assert sub.locked and sub.status == SubmissionStatus.IN_REVIEW
    payload = {
        "form": w["leave"].pk,
        "version": 1,
        "version_id": w["leave"].current_version_id,
        "submitter": w["worker"].pk,
        "submission": str(sub.client_uuid),
        "data": sub.data,
    }
    expected = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    assert sub.content_hash == expected and submissions.verify(sub)
    sig = Signature.objects.get(target_type="submission", target_id=sub.pk)
    assert (
        sig.person == w["worker"]
        and sig.pin_verified
        and sig.content_hash == expected
        and sig.device == "test"
    )
    step = SubmissionStep.objects.get(submission=sub)
    assert step.approver_position == w["head_a"] and step.decision == StepDecision.PENDING
    note = Notification.objects.get(person=w["sup"], kind="form.received")
    assert "کار شخصی" not in note.title  # no content in notifications

    # locked: service, API and the database itself refuse changes
    with pytest.raises(FormError, match="قفل"):
        submissions.save_answers(w["worker"], sub, {"days": "9"})
    client = login_as(w["worker"])
    api = client.patch(
        f"/api/forms/submissions/{sub.pk}/",
        json.dumps({"answers": {"days": 9}}),
        content_type="application/json",
    )
    assert api.status_code == 409
    assert client.get(f"/api/forms/submissions/{sub.pk}/").json()["locked"] is True
    with pytest.raises(DatabaseError), transaction.atomic():
        Submission.objects.filter(pk=sub.pk).update(data={"days": 9})
    with pytest.raises(DatabaseError), transaction.atomic():
        Submission.objects.filter(pk=sub.pk).update(locked=False)
    with pytest.raises(DatabaseError), transaction.atomic():
        Signature.objects.filter(pk=sig.pk).update(content_hash="x")
    page = client.get(f"/forms/s/{sub.pk}/").content.decode()
    assert "اثر انگشت دیجیتال" in page and sub.content_hash in page and "تغییر نکرده" in page


def test_hash_changes_when_content_changes(fw) -> None:
    w = fw
    sub = send(w, filled(w))
    original = sub.content_hash
    sub.data = {**sub.data, "days": 4.0}  # in memory only
    assert submissions.compute_hash(sub) != original and not submissions.verify(sub)
    sub.data = dict(reversed(list({**sub.data, "days": 3.0}.items())))  # key order does not matter
    assert submissions.compute_hash(sub) == original
    assert signing.content_hash({"a": 1}) != signing.content_hash({"a": 2})


# --- approval path -------------------------------------------------------------------------------


def test_direct_upstream_seen_approve_and_reject(fw, login_as) -> None:
    w = fw
    sub = send(w, filled(w))
    step = SubmissionStep.objects.get(submission=sub)
    client = login_as(w["sup"])
    page = client.get(f"/forms/s/{sub.pk}/").content.decode()
    # opening an approval step records «دیدم»; only «تأیید» and «رد» stay as buttons
    assert "تأیید" in page and "رد با توضیح" in page and f"steps/{step.pk}/seen/" not in page
    step.refresh_from_db()
    assert step.seen_at and step.decision == StepDecision.PENDING
    assert Notification.objects.filter(person=w["worker"], kind="form.seen").exists()
    with pytest.raises(FormError, match="توضیح"):
        submissions.decide(w["sup"], step, StepDecision.REJECTED)
    with pytest.raises(FormError):
        submissions.decide(w["worker2"], step, StepDecision.APPROVED)  # not the approver
    client.post(f"/forms/steps/{step.pk}/approve/")
    sub.refresh_from_db()
    assert sub.status == SubmissionStatus.APPROVED
    assert Notification.objects.filter(person=w["worker"], kind="form.approved").exists()

    other = send(w, filled(w))
    step2 = SubmissionStep.objects.get(submission=other)
    submissions.decide(w["sup"], step2, StepDecision.REJECTED, comment="تاریخ اشتباه است")
    other.refresh_from_db()
    assert other.status == SubmissionStatus.REJECTED
    with pytest.raises(FormError):
        submissions.decide(w["sup"], step2, StepDecision.APPROVED)


def test_multi_step_flow_and_allowed_list(fw, admin_person) -> None:
    w = fw
    set_flow(
        admin_person,
        w["leave"],
        [
            {"mode": "approve", "positions": [w["head_a"].pk]},
            {"mode": "seen", "positions": [w["manager"].pk]},
        ],
        True,
    )
    keys = {r.key for r in submissions.allowed_recipients(w["worker"], w["leave"])}
    assert f"pos:{w['head_a'].pk}" in keys and f"pos:{w['manager'].pk}" in keys
    with pytest.raises(FormError, match="مجاز نیست"):
        submissions.resolve_recipient(w["worker"], w["leave"], f"pos:{w['head_m'].pk}")
    sub = send(w, filled(w), recipient=f"pos:{w['manager'].pk}")  # «نه» -> chose the manager
    first = SubmissionStep.objects.get(submission=sub, step_no=0)
    assert first.approver_position == w["manager"]
    submissions.decide(w["mgr"], first, StepDecision.APPROVED)
    sub.refresh_from_db()
    second = SubmissionStep.objects.get(submission=sub, step_no=1)
    assert sub.status == SubmissionStatus.IN_REVIEW and sub.current_step == 1 and second.mode == "seen"
    assert Notification.objects.filter(person=w["worker"], kind="form.next_step").exists()
    with pytest.raises(FormError, match="فقط «دیدم»"):
        submissions.decide(w["mgr"], second, StepDecision.APPROVED)
    submissions.decide(w["mgr"], second, StepDecision.SEEN)
    sub.refresh_from_db()
    assert sub.status == SubmissionStatus.APPROVED


def test_approver_signs_when_the_form_requires_it(fw) -> None:
    w = fw
    w["leave"].requires_approver_signature = True
    w["leave"].save()
    sub = send(w, filled(w))
    step = SubmissionStep.objects.get(submission=sub)
    with pytest.raises(FormError, match="خالی"):
        submissions.decide(w["sup"], step, StepDecision.APPROVED, pin=PIN)
    submissions.decide(w["sup"], step, StepDecision.APPROVED, image=ink(), pin=PIN)
    step.refresh_from_db()
    assert step.signature is not None and step.signature.content_hash == sub.content_hash


def test_late_approval_is_followed_by_the_escalation_engine(fw) -> None:
    w = fw
    sub = send(w, filled(w))
    step = SubmissionStep.objects.get(submission=sub)
    escalation.run(now=step.created_at + timedelta(minutes=31))
    assert Notification.objects.filter(person=w["sup"], kind="followup.supervisor").exists()
    escalation.run(now=step.created_at + timedelta(minutes=121))
    assert Notification.objects.filter(person=w["mgr"], kind="followup.escalated").exists()
    assert DelayRecord.objects.filter(person=w["sup"], ref_type="forms.submission", ref_id=sub.pk).exists()
    submissions.decide(w["sup"], step, StepDecision.APPROVED)
    escalation.run(now=timezone.now() + timedelta(minutes=200))
    assert DelayRecord.objects.get(ref_type="forms.submission").actual_at is not None


def test_rls_on_submissions(fw) -> None:
    w = fw
    sub = send(w, filled(w))
    draft = filled(w, "worker2")
    with as_app(w["worker2"].pk) as cur:
        cur.execute("SELECT id FROM submissions")
        assert {r[0] for r in cur.fetchall()} == {draft.pk}
    with as_app(w["sup"].pk) as cur:
        cur.execute("SELECT id FROM submissions")
        seen = {r[0] for r in cur.fetchall()}
        assert sub.pk in seen and draft.pk not in seen


def test_autosave_refreshes_missing_list_and_takes_dates_without_slashes(fw, login_as) -> None:
    w = fw
    client = login_as(w["worker"])
    client.get(f"/forms/{w['leave'].pk}/fill/")
    sub = Submission.objects.get(submitter=w["worker"])
    page = client.get(f"/forms/s/{sub.pk}/").content.decode()
    assert 'id="kh-missing" data-missing="2"' in page and "data-kh-date" in page
    half = client.post(
        f"/forms/s/{sub.pk}/save/", {"from_date": "14050924", "kh_last": "1"}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert 'data-missing="1"' in half and 'hx-swap-oob="true"' in half and "تعداد روز" in half
    done = client.post(
        f"/forms/s/{sub.pk}/save/", {"days": "۶۰۰۰۰۰۰۰", "kh_last": "1"}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert 'data-missing="0"' in done and "این موارد را پر کنید" not in done
    sub.refresh_from_db()
    assert sub.data == {"from_date": "2026-12-15", "days": 60000000.0}
    other_page = client.post(f"/forms/s/{sub.pk}/save/", {"days": "2"}, HTTP_HX_REQUEST="true")
    assert "hx-swap-oob" not in other_page.content.decode()  # not the last page: nothing to refresh
