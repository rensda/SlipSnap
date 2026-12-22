"""PDF-Export: Seiten eines Dokuments als ein (durchsuchbares) PDF."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unicodedata
from itertools import islice
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, StreamObject

from . import ocr
from .storage import PDF_MIME

A4_DPI = 200
READ_TIMEOUT = 60  # Sekunden je Seite; danach kommt sie ohne Textebene ins PDF


def _image_pdf(data: bytes) -> bytes | None:
    """Foto mit Tesseract lesen: PDF-Seite mit unsichtbarer Textebene, None wenn das nicht klappt."""
    if not shutil.which("tesseract"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "page.jpg"
        src.write_bytes(data)
        out = Path(tmp) / "out"
        try:
            res = subprocess.run(
                ["tesseract", str(src), str(out), "-l", "deu+eng", "--dpi", str(A4_DPI), "pdf"],
                capture_output=True, timeout=READ_TIMEOUT, env=ocr.tesseract_env(),
            )
        except (subprocess.SubprocessError, OSError):
            return None  # lieber diese Seite ohne Textebene als gar kein Export
        pdf = out.with_suffix(".pdf")
        return pdf.read_bytes() if res.returncode == 0 and pdf.exists() else None


def _add_image_page(writer: PdfWriter, data: bytes, text: str) -> None:
    """Foto unverändert als Seite, der schon erkannte Text liegt unsichtbar darüber (Suchen, Kopieren).
    Die Zeilen sind gleichmäßig verteilt, sie liegen nicht genau auf den gedruckten Wörtern."""
    img = Image.open(io.BytesIO(data))
    if img.format != "JPEG" or img.mode not in ("RGB", "L"):
        img, buf = img.convert("RGB"), io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        data = buf.getvalue()
    w, h = img.width * 72 / A4_DPI, img.height * 72 / A4_DPI
    lines = [line.strip() for line in unicodedata.normalize("NFKC", text).splitlines() if line.strip()]
    step = h / (len(lines) + 1)
    ops = [f"q {w:.2f} 0 0 {h:.2f} 0 0 cm /Foto Do Q", "BT 3 Tr"]
    for i, line in enumerate(lines, start=1):
        # Courier: jedes Zeichen ist 0,6 Schriftgrößen breit, so passt auch eine lange Zeile auf die Seite
        size = min(step * 0.8, 14, w * 0.96 / (0.6 * len(line)))
        # die Standardschrift kennt nur Windows-1252: sonst Grundbuchstabe (č → c)
        chars = "".join(c if c.encode("cp1252", "ignore") else unicodedata.normalize("NFKD", c)[0] for c in line)
        ops.append(f"/Schrift {size:.3f} Tf 1 0 0 1 {w * 0.02:.2f} {h - i * step:.2f} Tm <{chars.encode('cp1252', 'replace').hex()}> Tj")
    n = NameObject
    photo, content = StreamObject(), StreamObject()
    photo.set_data(data)
    photo.update({n("/Type"): n("/XObject"), n("/Subtype"): n("/Image"), n("/Filter"): n("/DCTDecode"),
                  n("/Width"): NumberObject(img.width), n("/Height"): NumberObject(img.height),
                  n("/BitsPerComponent"): NumberObject(8),
                  n("/ColorSpace"): n("/DeviceGray" if img.mode == "L" else "/DeviceRGB")})
    content.set_data("\n".join(ops + ["ET"]).encode())
    font = DictionaryObject({n("/Type"): n("/Font"), n("/Subtype"): n("/Type1"), n("/BaseFont"): n("/Courier"),
                             n("/Encoding"): n("/WinAnsiEncoding")})
    page = writer.add_blank_page(w, h)
    page[n("/Contents")] = writer._add_object(content)
    page[n("/Resources")] = DictionaryObject({
        n("/XObject"): DictionaryObject({n("/Foto"): writer._add_object(photo)}),
        n("/Font"): DictionaryObject({n("/Schrift"): writer._add_object(font)})})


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
    writer = PdfWriter()
    for (mime, data), known in zip(pages, _texts_per_file(pages, text)):
        part = data if mime == PDF_MIME else None
        if part is None and known is None:
            part = _image_pdf(data)
        if part is None:
            _add_image_page(writer, data, known or "")
            continue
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
