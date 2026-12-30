"""Verschlüsselte Ablage der Dokumentseiten auf der Platte."""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import warnings

from PIL import Image, ImageOps, TiffImagePlugin

from . import crypto, limits, tidy

log = logging.getLogger("slipsnap.storage")

THUMB_SIZE = (480, 480)
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif", "image/gif"}
PDF_MIME = "application/pdf"
# 50 Megapixel: reicht für 48-MP-Handyfotos (8064×6048 ≈ 48,8 MP), begrenzt aber den
# Arbeitsspeicher beim Dekodieren (RGB: ca. 150 MB pro Bild).
MAX_PIXELS = 50_000_000
MAX_STRIPS = 100_000  # Streifen oder Kacheln in einem TIFF; üblich ist höchstens einer je Zeile und Farbe
# Gespeicherte Bilder: 3000 px an der langen Seite (A4 ≈ 250 dpi) und JPEG-Qualität 82.
# Ein 12-MP-Handyfoto wird dadurch etwa 3-mal kleiner, Text und Texterkennung bleiben gleich gut.
STORE_MAX_SIDE = 3000
STORE_QUALITY = 82
JPEG_MAX_SIDE = 65_500  # mehr Punkte je Seite kann JPEG nicht
# Pillow warnt ab MAX_IMAGE_PIXELS und bricht ab dem Doppelten ab; die Warnung wird
# in normalize_upload zum Fehler, damit gilt überall dieselbe Grenze.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


IMAGE_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF")  # JPEG samt MPO; Pillow kennt auch FITS, PSD, EPS …
MAX_EXIF_BLOCKS = 100  # Fotos haben einen je Bild; Pillow hängt sie quadratisch langsam aneinander (12 MB: 2 Minuten)
MAX_JPEG_SCANS = 100  # Durchgänge; üblich sind 1 bis 12. Bei 49 MP dauert jeder 0,04 s, auch wenn er nur 75 Byte hat
MAX_JPEG_SEGMENTS = 5000
MAX_JPEG_GAP = 65536  # Bytes ohne Bedeutung zwischen zwei Abschnitten; Pillow liest sie einzeln (24 MB: 11 s)
MAX_EXIF = 1024 ** 2  # Bytes; nur für die Drehung gelesen, 24 MB kosten 20 s und 1 GB Speicher
_JPEG_MARKER = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")


class UnsupportedFile(Exception):
    pass


def jpeg_bomb(data: bytes) -> bool:
    """Präpariertes JPEG aus lauter EXIF-Blöcken oder Durchgängen: Öffnen oder Dekodieren dauert Minuten bis Stunden.
    Liest die Abschnitte in derselben Reihenfolge wie libjpeg; was nach dem Bildende folgt (Video), zählt nicht."""
    if data[:2] != b"\xff\xd8":
        return False
    if data.count(b"Exif\0\0") > MAX_EXIF_BLOCKS:
        return True
    pos, scans = 2, 0
    for _ in range(MAX_JPEG_SEGMENTS):
        found = _JPEG_MARKER.search(data, pos)
        if not found or data[found.start() + 1] == 0xD9:
            return False
        if not scans and found.start() - pos > MAX_JPEG_GAP:
            return True
        marker, pos = data[found.start() + 1], found.end()
        if marker == 0x01 or marker == 0xD8:  # ohne Länge
            continue
        scans += marker == 0xDA
        if scans > MAX_JPEG_SCANS:
            return True
        pos += int.from_bytes(data[pos:pos + 2], "big")
    return True


# HEIC/HEIF (iPhone-Fotos) wandelt das Programm heif-convert aus libheif um
# (Debian-Pakete libheif-examples + libheif-plugin-libde265, LGPL/MIT). Es läuft
# als eigener Prozess, der GPL-lizenzierte HEVC-Encoder x265 ist nicht nötig.
HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs", b"mif1", b"msf1"}
HEIF_TIMEOUT = 120


def is_heif(data: bytes) -> bool:
    """Erkennt HEIF-Dateien am „ftyp“-Kasten (Haupt- und kompatible Marken)."""
    if len(data) < 16 or data[4:8] != b"ftyp":
        return False
    end = min(int.from_bytes(data[:4], "big"), len(data), 512)
    brands = [data[8:12]] + [data[i:i + 4] for i in range(16, end - 3, 4)]
    return any(b in HEIF_BRANDS for b in brands)


def heif_available() -> bool:
    return shutil.which("heif-convert") is not None


MAX_HEIF_BOXES = 5000  # iPhone-Fotos haben rund hundert; 25 MB aus leeren Kästen beschäftigen Python über eine Sekunde
_HEIF_CONTAINERS = {b"meta": 4, b"iprp": 0, b"ipco": 0}  # Kästen mit Unterkästen (Zahl = Kopf-Bytes)


def _boxes(data: bytes, start: int, end: int):
    """ISO-BMFF-Kästen in data[start:end]: (Typ, Inhalt-Anfang, Ende)."""
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        head = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
            head = 16
        elif size == 0:
            size = end - pos
        if size < head or pos + size > end:
            return
        yield kind, pos + head, pos + size
        pos += size


def heif_dimensions(data: bytes) -> list[tuple[int, int]]:
    """Bildgrößen aus den „ispe“-Kästen (meta/iprp/ipco), ohne das Bild zu dekodieren."""
    found: list[tuple[int, int]] = []
    count = 0

    def walk(start: int, end: int, depth: int) -> None:
        nonlocal count
        for kind, body, stop in _boxes(data, start, end):
            count += 1
            if count > MAX_HEIF_BOXES:
                raise UnsupportedFile("HEIC-Bild konnte nicht gelesen werden")
            if kind == b"ispe" and stop - body >= 12:
                found.append((int.from_bytes(data[body + 4:body + 8], "big"),
                              int.from_bytes(data[body + 8:body + 12], "big")))
            elif kind in _HEIF_CONTAINERS and depth < 4:
                walk(body + _HEIF_CONTAINERS[kind], stop, depth + 1)

    walk(0, len(data), 0)
    return found


def check_heif_size(data: bytes) -> None:
    """Lehnt HEIF-Bilder über MAX_PIXELS ab, bevor heif-convert sie dekodiert."""
    dims = heif_dimensions(data)
    if not dims:
        raise UnsupportedFile("HEIC-Bild konnte nicht gelesen werden")
    if any(w * h > MAX_PIXELS for w, h in dims):
        raise UnsupportedFile(f"Bild ist zu groß (max. {MAX_PIXELS // 1_000_000} Megapixel)")


def _decode_heif(data: bytes) -> Image.Image:
    """Dekodiert HEIC/HEIF mit heif-convert zu PNG und öffnet es mit Pillow.

    libheif wendet Drehung/Spiegelung (irot/imir) dabei selbst an.
    """
    if not heif_available():
        raise UnsupportedFile("HEIC-Bilder werden auf diesem Server nicht unterstützt")
    check_heif_size(data)  # vor dem Dekodieren: heif-convert würde das ganze Bild entpacken
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.heic"
        dst = Path(tmp) / "out.png"
        src.write_bytes(data)
        try:
            # Speichergrenze: die Leinwand abgeleiteter Bilder (iovl, grid) steht nicht in „ispe“
            res = limits.run(["heif-convert", "--quiet", str(src), str(dst)], timeout=HEIF_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise UnsupportedFile("HEIC-Bild konnte nicht gelesen werden") from exc
        # Bei mehreren Bildern in einer Datei nummeriert heif-convert (out-1.png …)
        outs = [dst] if dst.exists() else sorted(Path(tmp).glob("out-*.png"))
        if res.returncode != 0 or not outs:
            raise UnsupportedFile("HEIC-Bild konnte nicht gelesen werden")
        img = Image.open(io.BytesIO(outs[0].read_bytes()))
        img.load()
    # Orientierung ist bereits angewendet – EXIF darf nicht nochmal drehen
    img.info.pop("exif", None)
    return img


def _check_strips(data: bytes) -> None:
    """Vor dem Öffnen: Pillow legt für jeden Streifen und jede Kachel eines TIFF ein Objekt an, 25 MB voll davon belegten 1 GB."""
    try:
        fp = io.BytesIO(data)
        head = fp.read(8)
        ifd = TiffImagePlugin.ImageFileDirectory_v2(head + fp.read(8) if head[2] == 43 else head)
        fp.seek(ifd.next)
        ifd.load(fp)
        parts = [ifd[tag] for tag in (273, 324) if tag in ifd]
    except Exception:  # noqa: BLE001 – kein lesbares TIFF, dazu sagt Image.open mehr
        return
    if any(isinstance(p, tuple) and len(p) > MAX_STRIPS for p in parts):
        raise UnsupportedFile("Bild konnte nicht gelesen werden")


def _check_tiles(img: Image.Image) -> None:
    """Ein TIFF nennt die Größe seiner Kacheln selbst, und libtiff entpackt jede ganz: 100×100 Punkte mit einer Kachel von
    26.736×26.736 belegten 2 GB. Unkomprimierte Streifen liest Pillow alle, auch wenn Tausende auf dieselbe Stelle zeigen:
    Mit 3 MB dauerte das 19 Sekunden, mit 25 MB Stunden."""
    tags = getattr(img, "tag_v2", {})
    width, height = (int(tags.get(tag) or 0) for tag in (322, 323))
    if width and height and -(-img.width // width) * -(-img.height // height) * width * height > 2 * MAX_PIXELS:
        raise UnsupportedFile(f"Bild ist zu groß (max. {MAX_PIXELS // 1_000_000} Megapixel)")
    if img.format == "TIFF":
        area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in (t[1] for t in img.tile))
        if area > 2 * img.width * img.height * len(img.getbands()):
            raise UnsupportedFile("Bild konnte nicht gelesen werden")


def open_image(data: bytes) -> Image.Image:
    """Dekodiert ein hochgeladenes Bild (auch HEIC) mit Größengrenze, richtig gedreht (EXIF)."""
    heif = is_heif(data)
    if not heif and jpeg_bomb(data):
        raise UnsupportedFile("Bild konnte nicht gelesen werden")
    if data[:2] in (b"II", b"MM"):
        _check_strips(data)
    try:
        with warnings.catch_warnings():
            # Schutz vor „Dekompressionsbomben“: winzige Datei, riesiges Bild
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = _decode_heif(data) if heif else Image.open(io.BytesIO(data), formats=IMAGE_FORMATS)
            if img.width * img.height > MAX_PIXELS:
                raise UnsupportedFile(f"Bild ist zu groß (max. {MAX_PIXELS // 1_000_000} Megapixel)")
            _check_tiles(img)
            img.load()
    except UnsupportedFile:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise UnsupportedFile(f"Bild ist zu groß (max. {MAX_PIXELS // 1_000_000} Megapixel)") from exc
    except Exception as exc:
        raise UnsupportedFile("Nur Bilder (JPEG, PNG, HEIC, WebP) und PDFs werden unterstützt") from exc
    if any(len(img.info.get(key) or "") > MAX_EXIF for key in ("exif", "Raw profile type exif", "xmp", "XML:com.adobe.xmp")):
        heif = True  # ohne Drehung, siehe MAX_EXIF
    if not heif:
        img = ImageOps.exif_transpose(img)
    img.info.pop("comment", None)  # Pillow schriebe den Kommentar der Bilddatei sonst in jedes neue JPEG
    return img


def normalize_upload(data: bytes, mime: str) -> tuple[bytes, str, bytes | None]:
    """Gibt (Inhalt, MIME, Vorschaubild) zurück.

    Bilder werden gedreht (EXIF, quer fotografierte Bons nach der Textlage), als JPEG gespeichert und von Metadaten
    wie GPS-Position befreit. PDFs bleiben unverändert.
    """
    if data[:5] == b"%PDF-":
        return data, PDF_MIME, None
    return _finish(open_image(data))


def quick_store(data: bytes) -> tuple[bytes, str, bytes | None]:
    """Wie normalize_upload, aber ohne die langsamen Schritte (Lage, Zuschnitt, Verkleinern): die macht
    der Hintergrundauftrag mit finish_page, damit beim Sichern niemand darauf wartet."""
    if data[:5] == b"%PDF-":
        return data, PDF_MIME, None
    img = open_image(data)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    return _store(img, quality=95, limit=JPEG_MAX_SIDE)


def finish_page(data: bytes) -> tuple[bytes, bytes]:
    """Zweiter Teil zu quick_store: (Bild, Vorschaubild)."""
    content, _, thumb = _finish(open_image(data))
    return content, thumb


def _finish(img: Image.Image) -> tuple[bytes, str, bytes]:
    return _store(_straighten(img))


def _straighten(img: Image.Image, stored: bool = False) -> Image.Image:
    """Foto aufrecht drehen, begradigen und auf den Beleg zuschneiden. Ist nichts zu tun, kommt dasselbe Bild zurück."""
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    try:
        from .ocr import orientation

        if angle := orientation(img):  # quer oder kopfstehend fotografierter Bon
            img = img.rotate(angle, expand=True)
    except Exception:  # noqa: BLE001 – im Zweifel das Foto unverändert lassen
        log.exception("Lage-Erkennung fehlgeschlagen")
    try:
        from .ocr import text_boxes

        img = tidy.tidy(img, detect=text_boxes, stored=stored)  # nur der Beleg, gerade und ohne Tisch
    except Exception:  # noqa: BLE001 – im Zweifel das Foto unverändert lassen
        log.exception("Begradigen fehlgeschlagen")
    return img


def _store(img: Image.Image, quality: int = STORE_QUALITY, limit: int = STORE_MAX_SIDE) -> tuple[bytes, str, bytes]:
    if max(img.size) > limit:
        img.thumbnail((limit, limit), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue(), "image/jpeg", make_thumb(img)


def make_thumb(img: Image.Image) -> bytes:
    thumb = img.copy()
    thumb.thumbnail(THUMB_SIZE)
    out = io.BytesIO()
    thumb.save(out, "JPEG", quality=80)
    return out.getvalue()


def straighten_page(data: bytes, stored: bool = True) -> tuple[bytes, bytes] | None:
    """Gespeichertes Belegbild aufrecht drehen, begradigen und zuschneiden (für Belege, die eine ältere Version
    gespeichert hat). (Bild, Vorschaubild) oder None, wenn nichts zu tun ist.
    stored=False: auf ausdrücklichen Wunsch so zuschneiden wie ein neues Foto, siehe tidy.tidy."""
    img = open_image(data)
    done = _straighten(img, stored=stored)
    if done is img:
        return None
    content, _, thumb = _store(done)
    return content, thumb


class FileStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.retired = False  # nach dem Einspielen eines Backups: siehe routes_backup._restore_from

    def _dir(self, doc_id: str) -> Path:
        if self.retired:  # im Ordner liegen jetzt die eingespielten Belege
            raise OSError("Ein Backup wurde eingespielt")
        if not doc_id.isalnum():
            raise ValueError("ungültige ID")
        return self.root / doc_id[:2] / doc_id

    # Dateigeneration: beim Umschlüsseln (neuer Belegschlüssel) werden die Seiten unter neuen
    # Namen geschrieben, erst nach dem Commit der Datenbank verschwinden die alten Dateien.
    # Generation 0 behält die bisherigen Namen (1.bin, 1.thumb.bin).
    @staticmethod
    def _name(page_no: int, gen: int, thumb: bool) -> str:
        stem = f"{page_no}" if not gen else f"{page_no}.g{gen}"
        return f"{stem}.thumb.bin" if thumb else f"{stem}.bin"

    def page_name(self, doc_id: str, page_no: int, gen: int) -> str:
        """Dateiname einer Seite relativ zur Ablage."""
        return (self._dir(doc_id) / self._name(page_no, gen, False)).relative_to(self.root).as_posix()

    def write_page(self, doc_id: str, page_no: int, dek: bytes, data: bytes, thumb: bytes | None,
                   gen: int = 0) -> None:
        d = self._dir(doc_id)
        d.mkdir(parents=True, exist_ok=True)
        self._atomic(d / self._name(page_no, gen, False), crypto.encrypt(dek, data, f"{doc_id}/{page_no}/file"))
        if thumb:
            self.write_thumb(doc_id, page_no, dek, thumb, gen)

    def write_thumb(self, doc_id: str, page_no: int, dek: bytes, thumb: bytes, gen: int = 0) -> None:
        d = self._dir(doc_id)
        self._atomic(d / self._name(page_no, gen, True), crypto.encrypt(dek, thumb, f"{doc_id}/{page_no}/thumb"))

    def delete_thumb(self, doc_id: str, page_no: int, gen: int = 0) -> None:
        (self._dir(doc_id) / self._name(page_no, gen, True)).unlink(missing_ok=True)

    def read_page(self, doc_id: str, page_no: int, dek: bytes, thumb: bool = False, gen: int = 0) -> bytes:
        part = "thumb" if thumb else "file"
        blob = (self._dir(doc_id) / self._name(page_no, gen, thumb)).read_bytes()
        return crypto.decrypt(dek, blob, f"{doc_id}/{page_no}/{part}")

    def delete_generation(self, doc_id: str, gen: int, page_nos) -> None:
        """Löscht Seiten und Vorschaubilder einer Generation (z. B. nach dem Umschlüsseln)."""
        d = self._dir(doc_id)
        for page_no in page_nos:
            for thumb in (False, True):
                (d / self._name(page_no, gen, thumb)).unlink(missing_ok=True)

    def delete_document(self, doc_id: str) -> None:
        shutil.rmtree(self._dir(doc_id), ignore_errors=True)

    @staticmethod
    def _atomic(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)  # z. B. Platte voll: keine halbe Datei liegen lassen
            raise
