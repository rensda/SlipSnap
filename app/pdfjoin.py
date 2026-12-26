"""Fotos und PDFs zu einem PDF zusammenfügen.

Fremde PDFs öffnet pypdf dabei nur in einem eigenen Prozess mit Grenzen (python -m app.pdfjoin, siehe export.build_pdf).
Dieses Modul lädt deshalb weder numpy noch OpenCV: die belegen je Prozessorkern Speicher, der zur Grenze zählt.
"""
from __future__ import annotations

import io
import json
import sys
import unicodedata

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, StreamObject

from . import limits

A4_DPI = 200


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


def join(parts: list[tuple[bytes, str | None]], info: dict[str, str]) -> bytes:
    """parts: (PDF, None) oder (Foto, Text)."""
    writer = PdfWriter()
    for part, known in parts:
        if known is not None:
            _add_image_page(writer, part, known)
            continue
        try:
            reader = PdfReader(io.BytesIO(part))
            for page in reader.pages:
                writer.add_page(page)
        except Exception:
            continue
    writer.add_metadata(info)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _main() -> None:
    """Exportprozess: auf stdin eine Zeile JSON, danach die Dateien; auf stdout das PDF."""
    job = json.loads(sys.stdin.buffer.readline())
    limits.write_stdout(join([(sys.stdin.buffer.read(size), text) for size, text in job["parts"]], job["info"]))


if __name__ == "__main__":
    _main()
