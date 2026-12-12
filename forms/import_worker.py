"""Sandboxed reader for an uploaded blank form (PDF or image). Standalone: no Django, no DB, no network.

Run as:  python -I forms/import_worker.py <input-file> <output-dir>
It writes <output-dir>/result.json and one page-N.png preview per page. The parent process
(forms.form_import) runs it with a timeout and, on POSIX, CPU/memory limits, in an empty temp dir.

Text PDFs are read with pdfplumber (lines with font size, rectangles, tables). Pages without text and
images go to Tesseract OCR (Persian + English) when it is installed on this server; nothing is sent out.
"""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec: fixed tesseract argument list
import sys
import unicodedata
from pathlib import Path
from typing import Any

MAX_PAGES = 10
RENDER_DPI = 110


def _norm(text: str) -> str:
    # Arabic presentation forms (common in Persian PDFs) back to normal letters
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _ocr_lines(image_path: Path) -> list[dict[str, Any]] | None:
    exe = shutil.which("tesseract")
    if exe is None:
        return None
    try:
        langs = subprocess.run(  # noqa: S603
            [exe, "--list-langs"], capture_output=True, text=True, timeout=20, check=False
        ).stdout.split()
        lang = "+".join(x for x in ("fas", "eng") if x in langs) or "eng"
        out = subprocess.run(  # noqa: S603
            [exe, str(image_path), "stdout", "-l", lang, "tsv"],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in out.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) < 12 or not cols[11].strip():
            continue
        key = (cols[2], cols[3], cols[4])  # block, paragraph, line
        top, height = float(cols[7]), float(cols[9])
        row = rows.setdefault(key, {"words": [], "top": top, "size": height})
        row["words"].append(cols[11])
        row["size"] = max(row["size"], height)
    # Tesseract gives words of a right-to-left line in reading order already
    return [
        {"text": _norm(" ".join(r["words"])), "top": r["top"], "size": r["size"]}
        for r in sorted(rows.values(), key=lambda r: r["top"])
    ]


def _pdf(path: Path, out: Path) -> dict[str, Any]:
    import pdfplumber

    pages = []
    method = "text"
    with pdfplumber.open(path) as pdf:
        for n, page in enumerate(pdf.pages[:MAX_PAGES], start=1):
            image = out / f"page-{n}.png"
            page.to_image(resolution=RENDER_DPI).save(image)
            tables = []
            table_boxes = []
            for table in page.find_tables():
                rows = table.extract()
                if rows and len(rows[0]) > 1:
                    tables.append(
                        {"top": table.bbox[1], "header": [_norm(c or "") for c in rows[0]], "rows": len(rows)}
                    )
                    table_boxes.append(table.bbox)
            lines = []
            for line in page.extract_text_lines(return_chars=True):
                top = float(line["top"])
                if any(b[1] - 1 <= top <= b[3] + 1 for b in table_boxes):
                    continue
                size = max((float(c.get("size", 0)) for c in line.get("chars", [])), default=0.0)
                text = _norm(line["text"])
                if text:
                    lines.append({"text": text, "top": top, "size": size})
            if not lines and not tables:
                ocr = _ocr_lines(image)
                if ocr is None:
                    method = "none" if method != "ocr" else method
                else:
                    method = "ocr"
                    lines = ocr
            pages.append({"lines": lines, "tables": tables, "boxes": len(page.rects), "image": image.name})
        total = len(pdf.pages)
    return {"method": method, "pages": pages, "total_pages": total}


def _image(path: Path, out: Path) -> dict[str, Any]:
    from PIL import Image

    image = out / "page-1.png"
    with Image.open(path) as img:
        img.convert("RGB").save(image)
    lines = _ocr_lines(image)
    page = {"lines": lines or [], "tables": [], "boxes": 0, "image": image.name}
    return {"method": "ocr" if lines is not None else "none", "pages": [page], "total_pages": 1}


def main(argv: list[str]) -> int:
    src, out = Path(argv[1]), Path(argv[2])
    head = src.read_bytes()[:5]
    try:
        result = _pdf(src, out) if head.startswith(b"%PDF") else _image(src, out)
    except Exception as exc:
        result = {"error": type(exc).__name__}
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
