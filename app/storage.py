"""Verschlüsselte Ablage der Dokumentseiten auf der Platte."""
from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import warnings

from PIL import Image, ImageOps

from . import crypto, tidy

log = logging.getLogger("slipsnap.storage")

THUMB_SIZE = (480, 480)
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif", "image/gif"}
PDF_MIME = "application/pdf"
MAX_PIXELS = 120_000_000
# Gespeicherte Bilder: 3000 px an der langen Seite (A4 ≈ 250 dpi) und JPEG-Qualität 82.
# Ein 12-MP-Handyfoto wird dadurch etwa 3-mal kleiner, Text und Texterkennung bleiben gleich gut.
STORE_MAX_SIDE = 3000
STORE_QUALITY = 82
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class UnsupportedFile(Exception):
    pass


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


def _decode_heif(data: bytes) -> Image.Image:
    """Dekodiert HEIC/HEIF mit heif-convert zu PNG und öffnet es mit Pillow.

    libheif wendet Drehung/Spiegelung (irot/imir) dabei selbst an.
    """
    if not heif_available():
        raise UnsupportedFile("HEIC-Bilder werden auf diesem Server nicht unterstützt")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.heic"
        dst = Path(tmp) / "out.png"
        src.write_bytes(data)
        try:
            res = subprocess.run(["heif-convert", "--quiet", str(src), str(dst)],
                                 capture_output=True, timeout=HEIF_TIMEOUT)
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


def normalize_upload(data: bytes, mime: str) -> tuple[bytes, str, bytes | None]:
    """Gibt (Inhalt, MIME, Vorschaubild) zurück.

    Bilder werden gedreht (EXIF), als JPEG gespeichert und von Metadaten
    wie GPS-Position befreit. PDFs bleiben unverändert.
    """
    if data[:5] == b"%PDF-":
        return data, PDF_MIME, None
    heif = is_heif(data)
    try:
        with warnings.catch_warnings():
            # Schutz vor „Dekompressionsbomben“: winzige Datei, riesiges Bild
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = _decode_heif(data) if heif else Image.open(io.BytesIO(data))
            if img.width * img.height > MAX_PIXELS:
                raise UnsupportedFile("Bild ist zu groß (max. 120 Megapixel)")
            img.load()
    except UnsupportedFile:
        raise
    except Exception as exc:
        raise UnsupportedFile("Nur Bilder (JPEG, PNG, HEIC, WebP) und PDFs werden unterstützt") from exc
    if not heif:
        img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    try:
        img = tidy.tidy(img)  # Bonfoto begradigen und zuschneiden, wenn eindeutig erkennbar
    except Exception:  # noqa: BLE001 – im Zweifel das Foto unverändert lassen
        log.exception("Begradigen fehlgeschlagen")
    if max(img.size) > STORE_MAX_SIDE:
        img.thumbnail((STORE_MAX_SIDE, STORE_MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=STORE_QUALITY, optimize=True)
    thumb = img.copy()
    thumb.thumbnail(THUMB_SIZE)
    tout = io.BytesIO()
    thumb.save(tout, "JPEG", quality=80)
    return out.getvalue(), "image/jpeg", tout.getvalue()


class FileStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _dir(self, doc_id: str) -> Path:
        if not doc_id.isalnum():
            raise ValueError("ungültige ID")
        return self.root / doc_id[:2] / doc_id

    def write_page(self, doc_id: str, page_no: int, dek: bytes, data: bytes, thumb: bytes | None) -> None:
        d = self._dir(doc_id)
        d.mkdir(parents=True, exist_ok=True)
        self._atomic(d / f"{page_no}.bin", crypto.encrypt(dek, data, f"{doc_id}/{page_no}/file"))
        if thumb:
            self._atomic(d / f"{page_no}.thumb.bin", crypto.encrypt(dek, thumb, f"{doc_id}/{page_no}/thumb"))

    def write_thumb(self, doc_id: str, page_no: int, dek: bytes, thumb: bytes) -> None:
        d = self._dir(doc_id)
        self._atomic(d / f"{page_no}.thumb.bin", crypto.encrypt(dek, thumb, f"{doc_id}/{page_no}/thumb"))

    def read_page(self, doc_id: str, page_no: int, dek: bytes, thumb: bool = False) -> bytes:
        suffix = "thumb.bin" if thumb else "bin"
        part = "thumb" if thumb else "file"
        blob = (self._dir(doc_id) / f"{page_no}.{suffix}").read_bytes()
        return crypto.decrypt(dek, blob, f"{doc_id}/{page_no}/{part}")

    def delete_document(self, doc_id: str) -> None:
        shutil.rmtree(self._dir(doc_id), ignore_errors=True)

    @staticmethod
    def _atomic(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
