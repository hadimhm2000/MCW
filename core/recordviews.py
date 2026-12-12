"""«چه کسی چه چیز حساسی را دید» (record_views, section 12 of the data model).

Every opening of a sensitive record by someone other than its owner is written here, so a
person can see who opened their history or their forms (section 14.3, «قواعد اعتماد»).
Only the fact of the view is stored, never what was shown.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from django.db.models import Q

from core.models import RecordView
from core.rls import system_context

if TYPE_CHECKING:
    from identity.models import Person

PERSON_HISTORY = "person.history"
SUBMISSION = "forms.submission"
LETTER = "letters.letter"


def record_view(viewer: Person, target_type: str, target_id: int | str) -> RecordView:
    with system_context():
        return RecordView.objects.create(viewer=viewer, target_type=target_type, target_id=str(target_id))


def viewers_of(person: Person, since: datetime | None = None) -> list[RecordView]:
    """Who opened this person's history or one of their forms (never the person themself)."""
    from forms.models import Submission

    with system_context():
        sub_ids = [str(pk) for pk in Submission.objects.filter(submitter=person).values_list("pk", flat=True)]
        qs = RecordView.objects.filter(
            Q(target_type=PERSON_HISTORY, target_id=str(person.pk))
            | Q(target_type=SUBMISSION, target_id__in=sub_ids)
        ).exclude(viewer=person)
        if since is not None:
            qs = qs.filter(at__gte=since)
        return list(qs.order_by("-at", "-id")[:300])


def views_of(target_type: str, target_id: int | str) -> list[RecordView]:
    with system_context():
        return list(
            RecordView.objects.filter(target_type=target_type, target_id=str(target_id)).order_by("-at")
        )
