"""Who may open a file of a form: its photos/voices/attachments and its signatures follow the
submission's own visibility (the SQL function kh_can_see_submission, the same as the RLS policy)."""

from __future__ import annotations

from django.db import connection

from core.models import StoredFile
from core.rls import current_person_id
from identity.models import Person


def _can_see_submission(person: Person, submission_id: int) -> bool:
    if current_person_id() != person.pk:  # the SQL check uses the request's own person
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT kh_can_see_submission(%s)", [submission_id])
        row = cursor.fetchone()
    return bool(row and row[0])


def submission_ids_of_file(record: StoredFile) -> set[int]:
    from core.rls import system_context
    from forms.models import Signature, SubmissionStep
    from work.models import Attachment

    with system_context():
        ids = set(
            Attachment.objects.filter(owner_type="forms.submission", file=record).values_list(
                "owner_id", flat=True
            )
        )
        for target_type, target_id in Signature.objects.filter(image_file=record).values_list(
            "target_type", "target_id"
        ):
            if target_type == "submission":
                ids.add(target_id)
            elif target_type == "step":
                ids.update(
                    SubmissionStep.objects.filter(pk=target_id).values_list("submission_id", flat=True)
                )
    return ids


def can_read_form_file(person: Person, record: StoredFile) -> bool:
    return any(_can_see_submission(person, sid) for sid in submission_ids_of_file(record))
