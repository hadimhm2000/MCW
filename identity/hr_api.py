"""Generic REST adapter for an HR system: URL + key + field mapping (section 4.1).

The response may be a JSON list or an object holding the list at `records_path`
(dotted, e.g. "data.items"). Values are mapped with the same field mapping as files.
"""

from __future__ import annotations

from typing import Any

import httpx
from django.db import transaction

from core.crypto import decrypt, encrypt
from identity import hr_import
from identity.models import HrApiSource, ImportJob, ImportSource, Person

TIMEOUT_SECONDS = 20.0


class HrApiError(RuntimeError):
    """The HR API could not be read. The message is safe to show (Persian)."""


def set_api_key(source: HrApiSource, key: str) -> None:
    source.api_key_enc = encrypt(key) if key else None


def _dig(data: Any, path: str) -> Any:
    for part in [p for p in path.split(".") if p]:
        if not isinstance(data, dict) or part not in data:
            raise HrApiError("مسیر فهرست در پاسخ API پیدا نشد.")
        data = data[part]
    return data


def fetch_records(
    source: HrApiSource, *, transport: httpx.BaseTransport | None = None
) -> list[dict[str, str]]:
    headers = {"Accept": "application/json"}
    key = decrypt(source.api_key_enc)
    if key:
        headers[source.auth_header or "Authorization"] = key
    try:
        with httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport) as client:
            response = client.get(source.url, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise HrApiError("اتصال به API منابع انسانی ناموفق بود.") from None
    records = _dig(payload, source.records_path)
    if not isinstance(records, list):
        raise HrApiError("پاسخ API فهرست افراد نیست.")
    return [
        {str(k): "" if v is None else str(v) for k, v in r.items()} for r in records if isinstance(r, dict)
    ]


def preview_from_api(
    *,
    actor: Person | None,
    source: HrApiSource,
    deactivate_missing: bool,
    transport: httpx.BaseTransport | None = None,
) -> ImportJob:
    rows = fetch_records(source, transport=transport)
    return hr_import.build_preview(
        actor=actor,
        source=ImportSource.API,
        mapping=dict(source.mapping),
        rows=rows,
        deactivate_missing=deactivate_missing,
    )


@transaction.atomic
def sync_now(
    *, actor: Person | None, source: HrApiSource, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Scheduled sync: preview and apply in one go (every run is logged)."""
    job = preview_from_api(actor=actor, source=source, deactivate_missing=True, transport=transport)
    return hr_import.apply_job(actor=actor, job=job)
