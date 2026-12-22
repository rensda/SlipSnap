"""PDF-Export: Seiten eines Dokuments als ein (durchsuchbares) PDF."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter

from . import ocr

A4_DPI = 200
READ_TIMEOUT = 60  # Sekunden je Seite; danach kommt sie ohne Textebene ins PDF


def _image_pdf(data: bytes) -> bytes:
    """Bild als PDF-Seite – mit unsichtbarer Textebene, wenn Tesseract da ist."""
    if shutil.which("tesseract"):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "page.jpg"
            src.write_bytes(data)
            out = Path(tmp) / "out"
            try:
                res = subprocess.run(
                    ["tesseract", str(src), str(out), "-l", "deu+eng", "--dpi", str(A4_DPI), "pdf"],
                    capture_output=True, timeout=READ_TIMEOUT, env=ocr.tesseract_env(),
                )
                pdf = out.with_suffix(".pdf")
                if res.returncode == 0 and pdf.exists():
                    return pdf.read_bytes()
            except (subprocess.SubprocessError, OSError):
                pass  # lieber diese Seite ohne Textebene als gar kein Export
    img = Image.open(io.BytesIO(data)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=A4_DPI)
    return buf.getvalue()


def build_pdf(pages: list[tuple[str, bytes]], title: str = "", subject: str = "", keywords: str = "") -> bytes:
    writer = PdfWriter()
    for mime, data in pages:
        part = data if mime == "application/pdf" else _image_pdf(data)
        try:
            reader = PdfReader(io.BytesIO(part))
            for page in reader.pages:
                writer.add_page(page)
        except Exception:
            continue
    writer.add_metadata({"/Title": title or "Dokument", "/Subject": subject, "/Keywords": keywords,
                         "/Creator": "SlipSnap", "/Producer": "SlipSnap"})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def safe_filename(name: str, fallback: str = "Dokument") -> str:
    keep = "".join(ch if ch.isalnum() or ch in " ._-äöüÄÖÜß" else "_" for ch in name).strip(" ._")
    return (keep or fallback)[:80]
