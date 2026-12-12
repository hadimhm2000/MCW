"""Files of a letter (attachments, the secretariat scan, signatures) follow the letter's visibility."""

from __future__ import annotations

from core.models import StoredFile
from core.rls import system_context
from identity.models import Person


def can_read_letter_file(person: Person, record: StoredFile) -> bool:
    from forms.models import Signature
    from letters import services
    from letters.models import LetterFile

    with system_context():
        ids = set(LetterFile.objects.filter(file=record).values_list("letter_id", flat=True))
        ids |= set(
            Signature.objects.filter(image_file=record, target_type="letter").values_list(
                "target_id", flat=True
            )
        )
    return any(services.can_see(person, letter_id) for letter_id in ids)
