"""Texterkennung mit Tesseract (lokal) und PDF-Werkzeugen von Poppler."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

LANGS = "deu+eng"
TIMEOUT = 180
MIN_PDF_TEXT = 40  # Zeichen; darunter gilt ein PDF als gescannt
MAX_PDF_PAGES = 30


class OcrUnavailable(Exception):
    pass


def available() -> bool:
    return shutil.which("tesseract") is not None


def _prepare(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("L")
    # Kleine Fotos vergrößern, große verkleinern – Tesseract mag ca. 300 dpi
    longest = max(img.size)
    if longest < 1800:
        f = 1800 / longest
        img = img.resize((int(img.width * f), int(img.height * f)), Image.LANCZOS)
    elif longest > 4200:
        f = 4200 / longest
        img = img.resize((int(img.width * f), int(img.height * f)), Image.LANCZOS)
    return ImageOps.autocontrast(img, cutoff=1)


def _tesseract(path: Path, psm: str) -> str:
    out = subprocess.run(
        ["tesseract", str(path), "stdout", "-l", LANGS, "--psm", psm],
        capture_output=True, timeout=TIMEOUT, check=True,
    )
    return out.stdout.decode("utf-8", "replace")


def _amount_count(text: str) -> int:
    from .extract import AMOUNT

    return len(AMOUNT.findall(text))


def ocr_image(data: bytes) -> str:
    if not available():
        raise OcrUnavailable("Tesseract ist nicht installiert")
    img = _prepare(Image.open(io.BytesIO(data)))
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "page.png"
        img.save(src)
        # Zwei Lesarten: automatische Seitenaufteilung (gut für Briefe) und
        # ein einzelner Textblock (hält bei Kassenbons Betrag und Zeile
        # zusammen). Genommen wird die Lesart mit mehr erkannten Beträgen.
        auto = _tesseract(src, "3")
        block = _tesseract(src, "6")
        tall = img.height > 1.6 * img.width
        a, b = _amount_count(auto), _amount_count(block)
        text = block if b > a or (b == a and tall) else auto
        logo = _inverted_logo(img, Path(tmp), text)
        return f"{logo}\n{text}" if logo else text


def _inverted_logo(img: Image.Image, tmp: Path, text: str, also_plain: bool = False) -> str | None:
    """Logos sind oft weiße Schrift auf schwarzem Balken, die Tesseract übersieht.
    Fehlt oben eine bekannte Kette, wird der obere Teil invertiert noch einmal gelesen
    (bei PDFs mit eingebettetem Text auch normal, weil das Logo dort nur ein Bild ist).
    Übernommen wird nur ein bekannter Händlername, sonst nichts."""
    from .extract import known_merchant

    head = [l for l in text.splitlines() if l.strip()][:4]
    if known_merchant(head):
        return None
    top = img.crop((0, 0, img.width, max(1, int(img.height * 0.3))))
    variants = ([top] if also_plain else []) + [ImageOps.invert(top)]
    for i, variant in enumerate(variants):
        src = tmp / f"top{i}.png"
        variant.save(src)
        try:
            found = _tesseract(src, "11")
        except (subprocess.SubprocessError, OSError):
            continue
        name = known_merchant([l for l in found.splitlines() if l.strip()])
        if name:
            return name
    return None


def pdf_text(data: bytes) -> str:
    """Eingebetteter Text eines PDFs; bei Scans per OCR der gerenderten Seiten."""
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        text = ""
        if shutil.which("pdftotext"):
            res = subprocess.run(["pdftotext", "-layout", "-l", str(MAX_PDF_PAGES), str(pdf), "-"],
                                 capture_output=True, timeout=TIMEOUT)
            text = res.stdout.decode("utf-8", "replace") if res.returncode == 0 else ""
        if len(text.strip()) >= MIN_PDF_TEXT:
            logo = _pdf_logo(pdf, Path(tmp), text)
            return f"{logo}\n{text}" if logo else text
        if not shutil.which("pdftoppm"):
            return text
        subprocess.run(["pdftoppm", "-r", "300", "-scale-to", "3600", "-gray", "-png", "-l", str(MAX_PDF_PAGES), str(pdf), str(Path(tmp) / "p")],
                       capture_output=True, timeout=TIMEOUT * 2, check=True)
        parts = [ocr_image(p.read_bytes()) for p in sorted(Path(tmp).glob("p-*.png"))]
        return "\n\f\n".join(parts)


def _pdf_logo(pdf: Path, tmp: Path, text: str) -> str | None:
    """Händlerlogo oben auf Seite 1 eines Text-PDFs lesen (nur bekannte Ketten)."""
    if not shutil.which("pdftoppm") or not available():
        return None
    res = subprocess.run(["pdftoppm", "-r", "300", "-scale-to", "2400", "-gray", "-png", "-f", "1", "-l", "1",
                          "-singlefile", str(pdf), str(tmp / "logo")], capture_output=True, timeout=TIMEOUT)
    out = tmp / "logo.png"
    if res.returncode != 0 or not out.exists():
        return None
    with Image.open(out) as img:
        return _inverted_logo(_prepare(img), tmp, text, also_plain=True)


def pdf_thumbnail(data: bytes, size=(480, 480)) -> bytes | None:
    if not shutil.which("pdftoppm"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        res = subprocess.run(["pdftoppm", "-r", "60", "-scale-to", "600", "-png", "-f", "1", "-l", "1", "-singlefile", str(pdf), str(Path(tmp) / "t")],
                             capture_output=True, timeout=60)
        out = Path(tmp) / "t.png"
        if res.returncode != 0 or not out.exists():
            return None
        img = Image.open(out).convert("RGB")
        img.thumbnail(size)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return buf.getvalue()


def pdf_page_count(data: bytes) -> int:
    from pypdf import PdfReader

    try:
        return len(PdfReader(io.BytesIO(data)).pages)
    except Exception:
        return 1


def render_pdf_page(data: bytes, page: int, long_side: int = 1800) -> bytes | None:
    """Eine PDF-Seite als JPEG – für die Anzeige (iOS Safari zeigt PDFs in iframes nicht zuverlässig an)."""
    if not shutil.which("pdftoppm"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        res = subprocess.run(["pdftoppm", "-r", "150", "-scale-to", str(long_side), "-jpeg", "-jpegopt", "quality=85",
                              "-f", str(page), "-l", str(page), "-singlefile", str(pdf), str(Path(tmp) / "r")],
                             capture_output=True, timeout=60)
        out = Path(tmp) / "r.jpg"
        if res.returncode != 0 or not out.exists():
            return None
        return out.read_bytes()


def recognize(pages: list[tuple[str, bytes]]) -> str:
    texts = []
    for mime, data in pages:
        texts.append(pdf_text(data) if mime == "application/pdf" else ocr_image(data))
    return "\n\f\n".join(t.strip() for t in texts)
