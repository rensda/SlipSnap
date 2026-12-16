"""Verschlüsselte Ablage der Dokumentseiten auf der Platte."""
from __future__ import annotations

import io
import os
import shutil
from pathlib import Path

import warnings

from PIL import Image, ImageOps

from . import crypto

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

THUMB_SIZE = (480, 480)
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif", "image/gif"}
PDF_MIME = "application/pdf"
MAX_PIXELS = 120_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class UnsupportedFile(Exception):
    pass


def normalize_upload(data: bytes, mime: str) -> tuple[bytes, str, bytes | None]:
    """Gibt (Inhalt, MIME, Vorschaubild) zurück.

    Bilder werden gedreht (EXIF), als JPEG gespeichert und von Metadaten
    wie GPS-Position befreit. PDFs bleiben unverändert.
    """
    if data[:5] == b"%PDF-":
        return data, PDF_MIME, None
    try:
        with warnings.catch_warnings():
            # Schutz vor „Dekompressionsbomben“: winzige Datei, riesiges Bild
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            if img.width * img.height > MAX_PIXELS:
                raise UnsupportedFile("Bild ist zu groß (max. 120 Megapixel)")
            img.load()
    except UnsupportedFile:
        raise
    except Exception as exc:
        raise UnsupportedFile("Nur Bilder (JPEG, PNG, HEIC, WebP) und PDFs werden unterstützt") from exc
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90, optimize=True)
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
