"""PDF and Excel output of a report (section 14.2). Numbers stay numbers in Excel."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import TYPE_CHECKING

from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from core.templatetags.fa import format_duration, format_jdatetime
from reports.base import Filters, Report, Table

if TYPE_CHECKING:
    from identity.models import Person


def _plain(value: object) -> object:
    if isinstance(value, timedelta):
        return format_duration(value)
    if value is None:
        return ""
    return value


def to_xlsx(report: Report, tables: list[Table], filters: Filters) -> bytes:
    wb = Workbook()
    ws = wb.active
    if ws is None:  # pragma: no cover - a new workbook always has a sheet
        ws = wb.create_sheet()
    ws.title = report.title[:31]
    ws.sheet_view.rightToLeft = True
    ws.append([report.title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([filters.describe()])
    for table in tables:
        ws.append([])
        ws.append([table.title])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        ws.append(table.columns)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
        for row in table.rows:
            ws.append([_plain(c.value) for c in row])
        if table.note:
            ws.append([table.note])
    for column in ws.columns:
        for cell in column:
            cell.alignment = Alignment(horizontal="right", wrap_text=True)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_html(report: Report, tables: list[Table], filters: Filters, person: Person) -> str:
    from forms.printing import _font_faces

    return render_to_string(
        "reports/pdf.html",
        {
            "report": report,
            "tables": tables,
            "filters": filters.describe(),
            "fonts": _font_faces(),
            "made_at": format_jdatetime(timezone.now()),
            "made_by": person.full_name,
        },
    )


def to_pdf(report: Report, tables: list[Table], filters: Filters, person: Person) -> bytes:
    from forms.printing import html_to_pdf

    return html_to_pdf(to_html(report, tables, filters, person))
