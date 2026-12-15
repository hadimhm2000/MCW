"""Sandboxed converter for an uploaded letterhead design. Standalone: no Django, no DB, no network.

Run as:  python -I forms/letterhead_worker.py <input-file> <output-dir>
Writes <output-dir>/page.png (the first page / the composite image, at most 1240 px wide: A4 at 150 dpi)
and <output-dir>/result.json ({"ok": true, "width": .., "height": ..} or {"error": ".."}).

Accepted: PNG, JPEG, WebP, PDF (first page) and Illustrator files saved with PDF compatibility,
and layered Photoshop files (PSD: the flattened composite that Photoshop stores inside the file).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

WIDTH = 1240  # A4 width at 150 dpi
MAX_PIXELS = 40_000_000


def _pdf_page(path: Path):  # type: ignore[no-untyped-def]
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        if len(pdf) < 1:
            raise ValueError("empty")
        page = pdf[0]
        width_pt = page.get_width()
        scale = WIDTH / width_pt if width_pt else 2.0
        return page.render(scale=min(scale, 6.0)).to_pil()
    finally:
        pdf.close()


def convert(src: Path, out: Path) -> dict[str, object]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    head = src.read_bytes()[:8]
    if head.startswith(b"%PDF"):
        img = _pdf_page(src)
    else:
        img = Image.open(src)  # PNG, JPEG, WebP, PSD (composite)
        img.load()
    if img.mode in ("RGBA", "LA", "P"):
        base = Image.new("RGB", img.size, "white")
        base.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
        img = base
    else:
        img = img.convert("RGB")
    if img.width > WIDTH:
        img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.Resampling.LANCZOS)
    img.save(out / "page.png", format="PNG")
    return {"ok": True, "width": img.width, "height": img.height}


def main() -> None:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    try:
        result = convert(src, out)
    except Exception as exc:  # noqa: BLE001 - any failure is reported as "unreadable"
        result = {"error": type(exc).__name__}
    (out / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
