"""Texterkennung mit Tesseract (lokal) und PDF-Werkzeugen von Poppler."""
from __future__ import annotations

import io
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from . import limits

log = logging.getLogger("slipsnap.ocr")

LANGS = "deu+eng"
TIMEOUT = 180
MAX_PDF_TEXT = 4 * 1024 ** 2  # Bytes; mehr Text hat kein echtes Dokument, dann zählt nur das Seitenbild
MIN_PDF_TEXT = 40  # Zeichen; darunter gilt ein PDF als gescannt
MAX_PDF_PAGES = 30
# Sekunden je Beleg: Alle anderen Belege warten so lange. Danach liest nur noch RapidOCR ohne die zusätzlichen
# Lesarten bzw. bleiben die übrigen Seiten ohne Text.
QUICK_AFTER, STOP_AFTER = 600, 1800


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
    out = limits.run(["tesseract", str(path), "stdout", "-l", LANGS, "--psm", psm], timeout=TIMEOUT, check=True)
    return out.stdout.decode("utf-8", "replace")


def _amount_count(text: str) -> int:
    from .extract import AMOUNT, bounded

    return len(AMOUNT.findall(bounded(text)))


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

    from .extract import bounded, find_date

    def date_line(text: str):
        for line in text.splitlines():
            if d := find_date(bounded(line)):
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
    from .extract import DEPOSIT, bounded, extract, find_amount, find_date, find_merchant

    have, alt = extract(text), extract(other)
    lines = [l for l in other.splitlines() if l.strip()]
    head, tail = [], []
    if not have["merchant"] and alt["merchant"]:
        head = [l for l in lines[:8] if find_merchant(bounded(l)) == alt["merchant"]][:1]
    if not have["date"] and alt["date"]:
        tail += [l for l in lines if (d := find_date(bounded(l))) and d.isoformat() == alt["date"]][:1]
    if not have["amount"] and alt["amount"]:
        for i in range(len(lines)):
            pair = bounded("\n".join(lines[i:i + 2]))
            if (a := find_amount(pair)) is not None and f"{a:.2f}" == alt["amount"].lstrip("-"):
                tail += lines[i:i + 2]
                break
    full = "\n".join(head + [text.rstrip()] + tail) if head or tail else text
    if alt["doc_type"] != DEPOSIT and full != text and extract(full)["doc_type"] == DEPOSIT:
        return other  # Die andere Lesart sieht den Einkauf, von dem hier nur die Zeile mit dem Pfandbon ankäme
    return full


RAPID_MAX_SIDE = 2000  # größere Bilder verkleinert RapidOCR selbst auf diese Länge
RAPID_MAX_RATIO = 8  # schmalere Bilder füllt RapidOCR selbst nur auf, wenn sie quer liegen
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


def _rapid_input(img: Image.Image) -> tuple[np.ndarray, float]:
    """(BGR-Bild für die Engine, Faktor für die Boxen zurück auf das Original).

    Die Engine vergrößert die kurze Seite auf 736 Punkte. Bei sehr schmalen Streifen würde die lange Seite dabei
    riesig (ein Bild mit 1 × 3000 Punkten belegt viele GB), deshalb werden sie auf 1:4 weiß aufgefüllt – nur
    rechts bzw. unten, damit die Koordinaten der Boxen stimmen."""
    img, scale = img.convert("RGB"), 1.0
    if max(img.size) > RAPID_MAX_RATIO * min(img.size):
        if max(img.size) > RAPID_MAX_SIDE:
            scale = max(img.size) / RAPID_MAX_SIDE
            img.thumbnail((RAPID_MAX_SIDE, RAPID_MAX_SIDE))
        side = max(img.size) // 4
        padded = Image.new("RGB", (max(img.width, side), max(img.height, side)), "white")
        padded.paste(img, (0, 0))
        img = padded
    return np.asarray(img)[:, :, ::-1].copy(), scale


def rapid_text(img: Image.Image) -> str | None:
    engine = _rapid()
    if engine is None:
        return None
    from .ocr_lines import group_lines

    bgr = _rapid_input(img)[0]

    def read(cls: bool) -> str:
        with _rapid_lock:  # die Engine ist nicht für parallele Aufrufe gedacht
            # Schalter immer explizit: die Engine merkt sich sonst die Werte des letzten Aufrufs (text_boxes)
            r = engine(bgr, use_det=True, use_cls=cls, use_rec=True)
        return "\n".join(group_lines(r.boxes.tolist(), list(r.txts))) if r.boxes is not None else ""

    # Ohne Lagekorrektur je Zeile: sie dreht kurze Beträge auf den Kopf („0,99 €“ → „66'0“). Fotos stehen schon
    # aufrecht (orientation beim Speichern). Nur wenn kein Betrag lesbar ist, noch einmal mit – z. B. kopfstehende Scans.
    text = read(False)
    if not _amount_count(text) and len(alt := read(True)) > 1.5 * len(text):
        return alt
    return text


def text_boxes(img: Image.Image) -> np.ndarray | None:
    """Alle erkannten Textstellen als Vierecke (N × 4 × 2, je Box ab links oben im Uhrzeigersinn; nur Detektor, ohne
    Lesen) – damit das Zuschneiden beim Speichern weiß, wo der Beleg liegt, und keinen Text abschneidet.
    None, wenn RapidOCR fehlt."""
    engine = _rapid()
    if engine is None:
        return None
    bgr, scale = _rapid_input(img)
    with _rapid_lock:
        r = engine(bgr, use_cls=False, use_rec=False)
    return np.zeros((0, 4, 2)) if r.boxes is None else np.asarray(r.boxes, dtype=float) * scale


ORIENT_WORK = 1280  # Analysegröße (längste Seite) für die Lage-Erkennung


def _vertical_boxes(boxes) -> tuple[int, int]:
    """(Anzahl Textboxen, davon hochkant) – bei einem quer fotografierten Bon stehen die Zeilen senkrecht."""
    import math

    n = v = 0
    for b in boxes:
        w, h = math.dist(b[0], b[1]), math.dist(b[0], b[3])
        if max(w, h) < 1.5 * min(w, h):
            continue  # fast quadratisch (einzelne Zeichen, Logos): sagt nichts über die Lage
        n += 1
        v += h > w
    return n, v


def _read_score(engine, img: Image.Image) -> int:
    """Zahl der sicher gelesenen Zeichen ohne Lagekorrektur der Zeilen: kopfstehender Text
    wird dann kaum sicher gelesen (unsichere Boxen verwirft die Engine, RAPID_MIN_SCORE)."""
    r = engine(_rapid_input(img)[0], use_det=True, use_cls=False, use_rec=True)
    return sum(len(t.strip()) for t in (r.txts or ())) if r.boxes is not None else 0


def orientation(img: Image.Image) -> int:
    """Drehwinkel (gegen den Uhrzeigersinn, für Image.rotate), der den Beleg aufrecht stellt:
    0, 90, 180 oder 270. 0, wenn RapidOCR fehlt oder die Lage nicht eindeutig ist.

    Stehen die meisten Textzeilen senkrecht, ist das Foto quer: Gelesen wird um 90° und um 270°
    gedreht, gewählt wird die Drehung mit deutlich mehr sicher gelesenem Text. Liegen die Zeilen
    waagrecht, wird nur dann auch kopfstehend gelesen, wenn aufrecht wenig sicher erkannt wird."""
    engine = _rapid()
    if engine is None:
        return 0
    small = img.convert("RGB")
    small.thumbnail((ORIENT_WORK, ORIENT_WORK))
    with _rapid_lock:
        r = engine(_rapid_input(small)[0], use_cls=False, use_rec=False)
        boxes = r.boxes.tolist() if r.boxes is not None else []
        n, v = _vertical_boxes(boxes)
        if n < 5:
            return 0
        if v >= 0.7 * n:
            a, b = (_read_score(engine, small.rotate(k, expand=True)) for k in (90, 270))
            if max(a, b) >= 20 and max(a, b) >= 2 * min(a, b):
                return 90 if a > b else 270
            return 0
        if v > 0.3 * n:
            return 0  # gemischt: lieber nicht drehen
        up = _read_score(engine, small)
        if up >= 4 * len(boxes):  # im Schnitt mind. 4 sicher gelesene Zeichen je erkannter Textstelle: aufrecht
            return 0
        down = _read_score(engine, small.rotate(180))
        return 180 if down >= 20 and down >= 2 * max(up, 1) else 0


def ocr_image(data: bytes, quick: bool = False) -> str:
    """Hauptengine ist RapidOCR (deutlich genauer bei Handyfotos: Schatten, Knicke, Thermodruck).
    Fehlt ihr Händler, Datum oder Betrag, ergänzen die Tesseract-Lesarten (nicht bei quick); ohne RapidOCR
    arbeitet allein Tesseract."""
    from .extract import extract

    raw = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    text = rapid_text(raw)
    if text is not None:
        found = extract(text)
        if quick or all(found[k] for k in ("merchant", "date", "amount")) or not available():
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
    from .extract import bounded, just_a_word, known_merchant

    head = [l for l in bounded(text).splitlines() if l.strip()][:4]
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
        if name and not just_a_word(name, f"{name}\n{text}"):
            return name
    return None


def pdf_text(data: bytes, read: Callable[[bytes], str] | None = None) -> str:
    """Eingebetteter Text eines PDFs; bei Scans per OCR der gerenderten Seiten (mit ``read``)."""
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        text = ""
        if shutil.which("pdftotext"):
            out = Path(tmp) / "text.txt"  # nicht über stdout: das liefe ohne Grenze in den Speicher des Servers
            res = limits.run(["pdftotext", "-layout", "-l", str(MAX_PDF_PAGES), str(pdf), str(out)], timeout=TIMEOUT,
                             file=MAX_PDF_TEXT)
            text = out.read_text("utf-8", "replace") if res.returncode == 0 else ""
        if len(text.strip()) >= MIN_PDF_TEXT:
            logo = _pdf_logo(pdf, Path(tmp), text)
            return f"{logo}\n{text}" if logo else text
        if not shutil.which("pdftoppm"):
            return text
        limits.run(["pdftoppm", "-r", "300", "-scale-to", "3600", "-gray", "-png", "-l", str(MAX_PDF_PAGES), str(pdf), str(Path(tmp) / "p")],
                   timeout=TIMEOUT * 2, check=True)
        parts = [(read or ocr_image)(p.read_bytes()) for p in sorted(Path(tmp).glob("p-*.png"))]
        return "\n\f\n".join(parts)


def _pdf_logo(pdf: Path, tmp: Path, text: str) -> str | None:
    """Händlerlogo oben auf Seite 1 eines Text-PDFs lesen (nur bekannte Ketten)."""
    if not shutil.which("pdftoppm") or not available():
        return None
    try:
        res = limits.run(["pdftoppm", "-r", "300", "-scale-to", "2400", "-gray", "-png", "-f", "1", "-l", "1",
                          "-singlefile", str(pdf), str(tmp / "logo")], timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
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
        try:
            res = limits.run(["pdftoppm", "-r", "60", "-scale-to", "600", "-png", "-f", "1", "-l", "1", "-singlefile", str(pdf), str(Path(tmp) / "t")],
                             timeout=60)
        except subprocess.TimeoutExpired:
            return None
        out = Path(tmp) / "t.png"
        if res.returncode != 0 or not out.exists():
            return None
        img = Image.open(out).convert("RGB")
        img.thumbnail(size)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return buf.getvalue()


def pdf_page_count(data: bytes) -> int:
    """Mit Poppler, das die Seiten auch darstellt. pypdf hätte hier weder Zeit- noch Speichergrenze (siehe pdfsafe)."""
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        try:
            res = limits.run(["pdfinfo", str(pdf)], timeout=20)
        except (subprocess.SubprocessError, OSError):
            return 1
    found = re.search(rb"^Pages:\s+(\d+)", res.stdout, re.M)
    return int(found[1]) if found else 1


def render_pdf_page(data: bytes, page: int, long_side: int = 1800) -> bytes | None:
    """Eine PDF-Seite als JPEG – für die Anzeige (iOS Safari zeigt PDFs in iframes nicht zuverlässig an)."""
    if not shutil.which("pdftoppm"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "doc.pdf"
        pdf.write_bytes(data)
        try:
            res = limits.run(["pdftoppm", "-r", "150", "-scale-to", str(long_side), "-jpeg", "-jpegopt", "quality=85",
                              "-f", str(page), "-l", str(page), "-singlefile", str(pdf), str(Path(tmp) / "r")], timeout=60)
        except subprocess.TimeoutExpired:
            return None
        out = Path(tmp) / "r.jpg"
        if res.returncode != 0 or not out.exists():
            return None
        return out.read_bytes()


def recognize(pages: list[tuple[str, bytes]], cancelled: Callable[[], bool] = lambda: False) -> str:
    """Text aller Seiten. ``cancelled`` wird vor jeder Seite gefragt, ob der Beleg noch gebraucht wird."""
    start = time.monotonic()

    def stopped() -> bool:
        return time.monotonic() - start > STOP_AFTER or cancelled()

    def read(data: bytes) -> str:
        return "" if stopped() else ocr_image(data, quick=time.monotonic() - start > QUICK_AFTER)

    texts = []
    for mime, data in pages:
        if mime == "application/pdf":
            texts.append("" if stopped() else pdf_text(data, read))
        else:
            texts.append(read(data))
    if time.monotonic() - start > STOP_AFTER:
        log.warning("Texterkennung nach %d Minuten beendet: übrige Seiten ohne Text", STOP_AFTER // 60)
    return "\n\f\n".join(t.strip() for t in texts)
