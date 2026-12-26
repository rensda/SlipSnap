"""PDF-Export: Seiten eines Dokuments als ein (durchsuchbares) PDF."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import tempfile
from itertools import islice
from pathlib import Path

from . import limits, ocr, pdfjoin
from .pdfjoin import A4_DPI
from .storage import PDF_MIME

JOIN_TIMEOUT = 120  # Sekunden für das Zusammenfügen
log = logging.getLogger("slipsnap.export")
READ_TIMEOUT = 60  # Sekunden je Seite; danach kommt sie ohne Textebene ins PDF


class Failed(Exception):
    """Die Dateien lassen sich nicht zu einem PDF zusammenfügen; ``pages`` sind die einzelnen Dateien."""

    def __init__(self, pages: list[tuple[str, bytes]]):
        super().__init__("Diese Dateien lassen sich nicht zu einem PDF zusammenfügen")
        self.pages = pages


def _image_pdf(data: bytes) -> bytes | None:
    """Foto mit Tesseract lesen: PDF-Seite mit unsichtbarer Textebene, None wenn das nicht klappt."""
    if not shutil.which("tesseract"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "page.jpg"
        src.write_bytes(data)
        out = Path(tmp) / "out"
        try:
            res = limits.run(["tesseract", str(src), str(out), "-l", "deu+eng", "--dpi", str(A4_DPI), "pdf"],
                             timeout=READ_TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return None  # lieber diese Seite ohne Textebene als gar kein Export
        pdf = out.with_suffix(".pdf")
        return pdf.read_bytes() if res.returncode == 0 and pdf.exists() else None


def _texts_per_file(pages: list[tuple[str, bytes]], text: str | None) -> list[str | None]:
    """Gespeicherten Text den Dateien zuordnen: ocr.recognize trennt mit Seitenvorschub, je Foto ein Abschnitt,
    je PDF einer pro Seite. Passt die Anzahl nicht genau (z. B. leere PDF-Seite), ist nichts sicher: None."""
    if text is not None:
        counts = [min(ocr.pdf_page_count(data), ocr.MAX_PDF_PAGES) if mime == PDF_MIME else 1 for mime, data in pages]
        parts = text.split("\f")
        if len(parts) == sum(counts):
            rest = iter(parts)
            return ["\n".join(islice(rest, n)) for n in counts]
    return [None] * len(pages)


def build_pdf(pages: list[tuple[str, bytes]], title: str = "", subject: str = "", keywords: str = "",
              text: str | None = None) -> bytes:
    """text: schon erkannter Text des Dokuments; ohne ihn liest Tesseract die Fotos."""
    if len(pages) == 1 and pages[0][0] == PDF_MIME:
        return pages[0][1]  # unverändert: digitale Signaturen bleiben gültig, Formularfelder erhalten
    parts: list[tuple[bytes, str | None]] = []  # (PDF, None) oder (Foto, Text)
    for (mime, data), known in zip(pages, _texts_per_file(pages, text)):
        part = data if mime == PDF_MIME else _image_pdf(data) if known is None else None
        parts.append((data, known or "") if part is None else (part, None))
    info = {"/Title": title or "Dokument", "/Subject": subject, "/Keywords": keywords,
            "/Creator": "SlipSnap", "/Producer": "SlipSnap"}
    if all(mime != PDF_MIME for mime, _ in pages):
        return pdfjoin.join(parts, info)
    # Fremde PDFs nur in einem eigenen Prozess mit Grenzen: pypdf braucht für 300 KB PDFs sonst über 1 GB im Server
    head = json.dumps({"info": info, "parts": [(len(data), t) for data, t in parts]}).encode() + b"\n"
    size = sum(len(data) for data, _ in parts)
    try:
        proc = limits.run([sys.executable, "-m", "app.pdfjoin"], timeout=JOIN_TIMEOUT, input=head + b"".join(d for d, _ in parts),
                          memory=limits.MEMORY + 4 * size, file=4 * size + 64 * 1024 ** 2,
                          cwd=Path(__file__).resolve().parent.parent)
    except subprocess.TimeoutExpired as exc:
        raise Failed(pages) from exc
    if proc.returncode != 0 or not proc.stdout.startswith(b"%PDF-"):
        log.warning("PDF-Export abgebrochen (%s)", proc.returncode)
        raise Failed(pages)
    return proc.stdout


def safe_filename(name: str, fallback: str = "Dokument") -> str:
    keep = "".join(ch if ch.isalnum() or ch in " ._-äöüÄÖÜß" else "_" for ch in name).strip(" ._")
    return (keep or fallback)[:80]
