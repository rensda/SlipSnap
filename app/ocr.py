"""Texterkennung mit Tesseract (lokal) und PDF-Werkzeugen von Poppler."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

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


def _flatten(img: Image.Image) -> Image.Image:
    """Schatten und ungleichmäßige Beleuchtung ausgleichen: die Papierhelligkeit wird pro
    Bildbereich geschätzt (Schrift per Maximumfilter entfernt, dann geglättet) und
    herausgerechnet. Ein globaler Kontrastausgleich lässt Schattenbereiche grau, dort
    verliert Tesseract sonst ganze Spalten (z. B. die Beträge am rechten Bonrand)."""
    small = img.reduce(8) if min(img.size) >= 400 else img
    bg = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(6)).resize(img.size, Image.BILINEAR)
    a = np.asarray(img, dtype=np.float32) / np.maximum(np.asarray(bg, dtype=np.float32), 1.0) * 255.0
    return ImageOps.autocontrast(Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)), cutoff=1)


def _tesseract(path: Path, psm: str) -> str:
    out = subprocess.run(
        ["tesseract", str(path), "stdout", "-l", LANGS, "--psm", psm],
        capture_output=True, timeout=TIMEOUT, check=True,
    )
    return out.stdout.decode("utf-8", "replace")


def _amount_count(text: str) -> int:
    from .extract import AMOUNT

    return len(AMOUNT.findall(text))


def _score(text: str) -> tuple[int, int]:
    """Welche Lesart ist besser: zuerst die Zahl erkannter Felder (Händler, Datum, Betrag),
    dann die Zahl erkannter Beträge."""
    from .extract import extract

    found = extract(text)
    return sum(bool(found[k]) for k in ("merchant", "date", "amount")), _amount_count(text)


def _vote_date(readings: list[str]) -> str:
    """Datum per Mehrheit der Lesarten: Ziffern wie 2026/2020 oder 14/01 verwechselt die
    Texterkennung leicht, aber selten in allen Lesarten gleich. Die Datumszeile der besten
    Lesart wird bei Bedarf durch die der Mehrheit ersetzt."""
    from collections import Counter

    from .extract import find_date

    def date_line(text: str):
        for line in text.splitlines():
            if d := find_date(line):
                return line, d
        return None, None

    best = readings[0]
    found = [date_line(t) for t in readings]
    votes = Counter(d for _, d in found if d)
    if not votes:
        return best
    top, n = votes.most_common(1)[0]
    line, d = found[0]
    if d is None or d == top or votes[d] >= n:
        return best
    better = next(l for l, x in found if x == top)
    return best.replace(line, better, 1)


def _complete(text: str, other: str) -> str:
    """Felder, die nur die andere Lesart erkannt hat, aus ihr ergänzen: deren Zeile wird
    angehängt (Händler vorangestellt). Bei schwierigen Fotos liest oft jede Lesart einen
    anderen Teil richtig („Bon 10-12-2026“ hier, „Gesamt 84,20“ dort)."""
    from .extract import extract, find_amount, find_date, find_merchant

    have, alt = extract(text), extract(other)
    lines = [l for l in other.splitlines() if l.strip()]
    head, tail = [], []
    if not have["merchant"] and alt["merchant"]:
        head = [l for l in lines[:8] if find_merchant(l) == alt["merchant"]][:1]
    if not have["date"] and alt["date"]:
        tail += [l for l in lines if (d := find_date(l)) and d.isoformat() == alt["date"]][:1]
    if not have["amount"] and alt["amount"]:
        for i in range(len(lines)):
            pair = "\n".join(lines[i:i + 2])
            if (a := find_amount(pair)) is not None and f"{a:.2f}" == alt["amount"]:
                tail += lines[i:i + 2]
                break
    return "\n".join(head + [text.rstrip()] + tail) if head or tail else text


RAPID_MIN_SCORE = 0.8  # unsichere Boxen verwerfen (v. a. stilisierte Logos wie „Jkb“ über dem Händlernamen)
_rapid_engine = None
_rapid_lock = threading.Lock()


def _rapid():
    """RapidOCR (PP-OCR-Modelle über ONNX Runtime, im pip-Paket enthalten, läuft offline).
    None, wenn nicht installiert."""
    global _rapid_engine
    with _rapid_lock:
        if _rapid_engine is None:
            try:
                from rapidocr import RapidOCR
            except ImportError:
                _rapid_engine = False
            else:
                _rapid_engine = RapidOCR(params={"Global.log_level": "warning", "Global.text_score": RAPID_MIN_SCORE})
        return _rapid_engine or None


def rapid_text(img: Image.Image) -> str | None:
    engine = _rapid()
    if engine is None:
        return None
    from .ocr_lines import group_lines

    with _rapid_lock:  # die Engine ist nicht für parallele Aufrufe gedacht
        # Schalter immer explizit: die Engine merkt sich sonst die Werte des letzten Aufrufs (text_boxes)
        r = engine(np.asarray(img.convert("RGB"))[:, :, ::-1].copy(), use_det=True, use_cls=True, use_rec=True)  # BGR
    if r.boxes is None:
        return ""
    return "\n".join(group_lines(r.boxes.tolist(), list(r.txts)))


def text_boxes(img: Image.Image) -> list[tuple[int, int, int, int]] | None:
    """Rechtecke aller erkannten Textstellen (nur Detektor, ohne Lesen) – damit das Zuschneiden
    beim Speichern keinen Text abschneidet. None, wenn RapidOCR fehlt."""
    engine = _rapid()
    if engine is None:
        return None
    with _rapid_lock:
        r = engine(np.asarray(img.convert("RGB"))[:, :, ::-1].copy(), use_cls=False, use_rec=False)
    if r.boxes is None:
        return []
    return [(int(min(p[0] for p in b)), int(min(p[1] for p in b)), int(max(p[0] for p in b)), int(max(p[1] for p in b)))
            for b in r.boxes.tolist()]


def ocr_image(data: bytes) -> str:
    """Hauptengine ist RapidOCR (deutlich genauer bei Handyfotos: Schatten, Knicke, Thermodruck).
    Fehlt ihr Händler, Datum oder Betrag, ergänzen die Tesseract-Lesarten; ohne RapidOCR
    arbeitet allein Tesseract."""
    from .extract import extract

    raw = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    text = rapid_text(raw)
    if text is not None:
        found = extract(text)
        if all(found[k] for k in ("merchant", "date", "amount")) or not available():
            return text
        try:
            return _complete(text, _tesseract_ocr(raw))
        except (subprocess.SubprocessError, OSError):
            return text
    return _tesseract_ocr(raw)


def _tesseract_ocr(raw: Image.Image) -> str:
    if not available():
        raise OcrUnavailable("Tesseract ist nicht installiert")
    img = _prepare(raw)
    with tempfile.TemporaryDirectory() as tmp:
        flat, plain = Path(tmp) / "flat.png", Path(tmp) / "page.png"
        _flatten(img).save(flat)
        img.save(plain)
        # Lesarten: automatische Seitenaufteilung (gut für Briefe) und ein einzelner Textblock
        # (hält bei Kassenbons Betrag und Zeile zusammen), jeweils mit Schattenausgleich und,
        # als Rückfall, ohne. Genommen wird die Lesart mit den meisten erkannten Feldern;
        # was ihr fehlt, ergänzen die anderen.
        modes = ("6", "3") if img.height > 1.6 * img.width else ("3", "6")
        readings = [_tesseract(src, psm) for src in (flat, plain) for psm in modes]
        readings.sort(key=_score, reverse=True)  # stabil: bei Gleichstand die frühere Lesart
        text = _vote_date(readings)
        for other in readings[1:]:
            text = _complete(text, other)
        # Logo im nicht ausgeglichenen Bild suchen: der Ausgleich hellt dunkle Balken auf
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
