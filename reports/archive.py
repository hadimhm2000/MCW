"""Forms archive (section 11.7): search signed forms by form, date, person and status.

Access is exactly the RLS rule of submissions (kh_can_see_submission): the filler, the
recipients, the filler's upstream chain, the CEO and the admin - except «محرمانه» forms, which
only the filler and the recipients see. Every opening of an archived form is written to
record_views by the submission page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db.models import Q

from core.rls import current_person_id, system_context
from core.text import search_key
from reports.base import Filters, visible_current

if TYPE_CHECKING:
    from forms.models import Submission
    from identity.models import Person

STATUSES = (
    ("signed", "امضاشده"),
    ("in_review", "در حال بررسی"),
    ("approved", "تأییدشده"),
    ("rejected", "رد شده"),
    ("cancelled", "لغو شده"),
)


@dataclass
class ArchiveQuery:
    text: str = ""  # form title / keywords
    person: str = ""  # submitter name or employee code
    status: str = ""
    secret: bool = False  # «محرمانه» forms are kept and listed separately

    @classmethod
    def parse(cls, data: Any) -> ArchiveQuery:
        status = str(data.get("status", ""))
        return cls(
            text=str(data.get("q", ""))[:100],
            person=str(data.get("who", ""))[:100],
            status=status if status in dict(STATUSES) else "",
            secret=data.get("secret") == "1",
        )


def search(person: Person, query: ArchiveQuery, filters: Filters) -> list[Submission]:
    """Runs inside the request's rls_context; never wider than the person's own visibility."""
    from forms.models import Submission
    from identity.models import Person as PersonModel

    if current_person_id() != person.pk:
        return []
    qs = Submission.objects.exclude(status="draft").filter(**filters.window("signed_at"))
    if query.secret:
        qs = qs.filter(form_version__form__confidentiality="secret")
    else:
        qs = qs.exclude(form_version__form__confidentiality="secret")
    if query.text.strip():
        qs = qs.filter(form_version__form__search_text__contains=search_key(query.text))
    if query.status:
        qs = qs.filter(status=query.status)
    if query.person.strip():
        words = query.person.split()
        with system_context():
            cond = Q(employee_code=query.person.strip())
            for w in words:
                cond |= Q(first_name__icontains=w) | Q(last_name__icontains=w)
            ids = list(PersonModel.objects.filter(cond).values_list("pk", flat=True)[:500])
        qs = qs.filter(submitter_id__in=ids)
    rows = list(visible_current(qs, "kh_can_see_submission").order_by("-signed_at", "-id")[:200])
    from chat.services import directory

    with system_context():
        forms = {
            s.pk: s.form_version.form
            for s in Submission.objects.filter(pk__in=[r.pk for r in rows]).select_related(
                "form_version__form"
            )
        }
    people = directory(r.submitter_id for r in rows)
    for r in rows:
        r.archive_form = forms.get(r.pk)
        r.archive_submitter = people.get(r.submitter_id)
    return rows
