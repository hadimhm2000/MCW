"""2026-12-15 owner: the admin uploads the letterhead itself (image, PDF or layered PSD)."""

from __future__ import annotations

import io
from typing import Any

import pytest
from PIL import Image, ImageDraw

from forms import letterheads, printing
from forms.library import FormError
from letters.tests.test_letters import lw, sent  # noqa: F401
from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


def design(fmt: str, size: tuple[int, int] = (1240, 1754)) -> bytes:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, size[0], 200), fill=(30, 58, 95))
    draw.rectangle((0, size[1] - 100, size[0], size[1]), fill=(199, 154, 59))
    out = io.BytesIO()
    img.save(out, fmt, resolution=150) if fmt == "PDF" else img.save(out, fmt)
    return out.getvalue()


def test_pdf_and_image_designs_become_one_page(admin_person: Any) -> None:
    png, width, height = letterheads.design_png(design("PDF"))
    assert png.startswith(b"\x89PNG") and width == 1240 and 1700 < height < 1800
    lh = letterheads.save(admin_person, name="طرح", fields={}, design=design("PDF"), design_name="lh.pdf")
    assert lh.background_file_id and lh.fields["design_full"] is True and lh.fields["top_mm"] == 45
    strip = letterheads.save(admin_person, name="نوار", fields={}, design=design("PNG", (1240, 220)))
    assert strip.fields["design_full"] is False and 40 <= strip.fields["top_mm"] <= 50
    kept = letterheads.save(admin_person, letterhead=lh, name="طرح", fields={"top_mm": "۶۰"})
    assert kept.background_file_id == lh.background_file_id and kept.fields["top_mm"] == 60
    with pytest.raises(FormError):
        letterheads.save(admin_person, name="بد", fields={}, design=b"not a picture")


def test_letter_prints_on_the_design(lw: dict[str, Any], admin_person: Any) -> None:  # noqa: F811
    from core.rls import rls_context

    w = lw
    letter = sent(w, ["worker"])
    letterheads.save(admin_person, name="طرح", fields={"company": "x"}, design=design("PDF"), is_default=True)
    with rls_context(w["mgr"].pk):
        entry = printing.request_print(w["mgr"], "letter", letter.pk, base_url="https://kh.test/")
        html = printing.render_html(entry, "https://kh.test/v/x/")
    assert 'class="design"' in html and "block-size: 45mm" in html
    pdf = printing.html_to_pdf(html)
    assert pdf.startswith(b"%PDF-")
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    page = pdfium.PdfDocument(pdf)[0].render(scale=0.5).to_pil().convert("RGB")
    assert (
        page.getpixel((page.width // 2, 10))[2] > page.getpixel((page.width // 2, 10))[0]
    )  # navy band on top
