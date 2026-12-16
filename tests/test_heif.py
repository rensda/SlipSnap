"""HEIC/HEIF-Fotos (iPhone) werden über heif-convert (libheif) eingelesen."""
import io
from pathlib import Path

import pytest
from PIL import Image

from app import storage
from app.storage import UnsupportedFile, is_heif, normalize_upload

SAMPLE = Path(__file__).parent / "fixtures" / "sample.heic"  # 64×48, links blau, rechts orange

needs_heif = pytest.mark.skipif(not storage.heif_available(), reason="heif-convert fehlt")


def test_is_heif_detects_brands():
    assert is_heif(SAMPLE.read_bytes())
    assert not is_heif(b"\xff\xd8\xff\xe0" + b"\0" * 32)
    assert not is_heif(b"%PDF-1.7" + b"\0" * 32)
    # AVIF ist zwar auch ISO-BMFF, aber kein HEIC
    assert not is_heif(b"\0\0\0\x1cftypavif\0\0\0\0avifmif2miaf" + b"\0" * 16)


@needs_heif
def test_heic_upload_becomes_jpeg():
    data, mime, thumb = normalize_upload(SAMPLE.read_bytes(), "image/heic")
    assert mime == "image/jpeg" and data[:2] == b"\xff\xd8" and thumb[:2] == b"\xff\xd8"
    img = Image.open(io.BytesIO(data)).convert("RGB")
    assert img.size == (64, 48)
    left, right = img.getpixel((8, 24)), img.getpixel((56, 24))
    assert left[2] > 200 and left[0] < 60      # blau
    assert right[0] > 200 and right[2] < 60    # orange


@needs_heif
def test_broken_heic_rejected():
    broken = SAMPLE.read_bytes()[:120]
    with pytest.raises(UnsupportedFile):
        normalize_upload(broken, "image/heic")


def test_heic_without_decoder_rejected(monkeypatch):
    monkeypatch.setattr(storage, "heif_available", lambda: False)
    with pytest.raises(UnsupportedFile, match="HEIC"):
        normalize_upload(SAMPLE.read_bytes(), "image/heic")


def test_pillow_heif_not_used():
    """pillow-heif bringt den GPL-Encoder x265 mit und soll nicht mehr nötig sein."""
    req = (Path(__file__).parents[1] / "requirements.txt").read_text().lower()
    assert "pillow-heif" not in req and "pillow_heif" not in req
