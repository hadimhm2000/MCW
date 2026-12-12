"""Building blocks of the reports (section 14.2): filters, tables, the registry and scope helpers.

A report never reads more than its viewer may see: every row set is cut by the same database
functions that RLS uses (kh_can_see_request, kh_can_see_task, kh_can_see_handover,
kh_can_see_person, kh_can_see_submission, kh_can_see_letter).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from django.db import connection
from django.db.models import Model, QuerySet
from django.utils import timezone

from core.jalali import parse_user_date
from core.templatetags.fa import format_duration, format_jdate, to_fa_digits

if TYPE_CHECKING:
    from identity.models import Person


class ReportError(ValueError):
    pass


@dataclass
class Filters:
    date_from: date | None = None
    date_to: date | None = None
    unit_id: int | None = None
    person_id: int | None = None
    kind: str = ""
    raw: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, data: Any) -> Filters:
        """From GET parameters or a stored schedule filter (Jalali dates as typed by the user)."""
        raw = {k: str(data.get(k, "") or "").strip() for k in ("from", "to", "unit", "person", "kind")}
        out = cls(kind=raw["kind"][:60], raw={k: v for k, v in raw.items() if v})
        if raw["from"]:
            out.date_from = parse_user_date(raw["from"])
        if raw["to"]:
            out.date_to = parse_user_date(raw["to"])
        for key, attr in (("unit", "unit_id"), ("person", "person_id")):
            if raw[key]:
                if not raw[key].isdigit():
                    raise ReportError("فیلتر نامعتبر است.")
                setattr(out, attr, int(raw[key]))
        if out.date_from and out.date_to and out.date_from > out.date_to:
            raise ReportError("تاریخ شروع بعد از تاریخ پایان است.")
        return out

    def window(self, field_name: str) -> dict[str, datetime]:
        """ORM lookups for the Jalali date range (whole local days)."""
        tz = timezone.get_current_timezone()
        out: dict[str, datetime] = {}
        if self.date_from:
            out[f"{field_name}__gte"] = datetime.combine(self.date_from, time.min, tzinfo=tz)
        if self.date_to:
            out[f"{field_name}__lt"] = datetime.combine(self.date_to + timedelta(days=1), time.min, tzinfo=tz)
        return out

    def query(self, **extra: str) -> str:
        return urlencode({**self.raw, **{k: v for k, v in extra.items() if v}})

    def describe(self) -> str:
        parts = []
        if self.date_from:
            parts.append(f"از {format_jdate(self.date_from)}")
        if self.date_to:
            parts.append(f"تا {format_jdate(self.date_to)}")
        return " ".join(parts) or "همه زمان‌ها"


@dataclass
class Cell:
    value: Any
    href: str = ""

    @property
    def text(self) -> str:
        if isinstance(self.value, timedelta):
            return format_duration(self.value)
        if self.value is None:
            return "—"
        if isinstance(self.value, float):
            return to_fa_digits(f"{self.value:.0f}")
        return to_fa_digits(self.value)


@dataclass
class Table:
    title: str
    columns: list[str]
    rows: list[list[Cell]] = field(default_factory=list)
    note: str = ""


@dataclass
class Record:
    title: str
    url: str
    at: datetime | None
    status: str = ""


@dataclass(frozen=True)
class Report:
    key: str
    title: str
    audience: str  # «چه کسی می‌بیند», shown under the title
    allowed: Callable[[Person], bool]
    build: Callable[[Person, Filters], list[Table]]
    drill: Callable[[Person, Filters, str, str], list[Record]] | None = None
    kinds: Callable[[], list[tuple[str, str]]] | None = None  # choices of the «نوع» filter


REPORTS: dict[str, Report] = {}


def register(report: Report) -> None:
    REPORTS[report.key] = report


def available(person: Person) -> list[Report]:
    return [r for r in REPORTS.values() if r.allowed(person)]


def get(person: Person, key: str) -> Report | None:
    report = REPORTS.get(key)
    return report if report is not None and report.allowed(person) else None


def link(key: str, filters: Filters, metric: str, group: str = "") -> str:
    return f"/reports/{key}/list/?" + filters.query(metric=metric, group=group)


def _keep(qs: QuerySet[Any], sql: str, params: list[Any]) -> QuerySet[Any]:
    ids = list(qs.values_list("pk", flat=True))
    if not ids:
        return qs.none()
    with connection.cursor() as cur:
        cur.execute(sql, [ids, *params])
        allowed = [row[0] for row in cur.fetchall()]
    out: QuerySet[Any] = qs.filter(pk__in=allowed)
    return out


# Only these database functions may be named (they are interpolated into SQL).
TWO_ARG = frozenset({"kh_can_see_request", "kh_can_see_task", "kh_can_see_handover", "kh_can_see_person"})
CURRENT = frozenset({"kh_can_see_submission", "kh_can_see_letter"})


def visible_to(qs: QuerySet[Any], function: str, viewer: Person) -> QuerySet[Any]:
    """Keep only rows the viewer may see, using a two-argument visibility function."""
    if function not in TWO_ARG:
        raise ValueError(function)
    sql = f"SELECT x FROM unnest(%s::bigint[]) AS x WHERE {function}(%s, x)"  # noqa: S608 - allow-listed
    return _keep(qs, sql, [viewer.pk])


def visible_current(qs: QuerySet[Any], function: str) -> QuerySet[Any]:
    """Same for one-argument functions that read kh_current_person() (run inside rls_context)."""
    if function not in CURRENT:
        raise ValueError(function)
    return _keep(qs, f"SELECT x FROM unnest(%s::bigint[]) AS x WHERE {function}(x)", [])  # noqa: S608


def average(values: list[timedelta]) -> timedelta | None:
    return sum(values, timedelta()) / len(values) if values else None


def percent(part: int, whole: int) -> str:
    return to_fa_digits(f"{round(100 * part / whole)}٪") if whole else "—"


def model_label(obj: Model) -> str:
    return str(obj._meta.verbose_name)
