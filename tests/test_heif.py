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


def _box(kind: bytes, body: bytes) -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + kind + body


def _heif_with_size(width: int, height: int) -> bytes:
    """Minimales HEIF-Gerüst: nur ftyp und meta/iprp/ipco/ispe, keine Bilddaten."""
    ispe = _box(b"ispe", b"\0\0\0\0" + width.to_bytes(4, "big") + height.to_bytes(4, "big"))
    meta = _box(b"meta", b"\0\0\0\0" + _box(b"iprp", _box(b"ipco", ispe)))
    return _box(b"ftyp", b"heic\0\0\0\0mif1heic") + meta


def test_heif_dimensions_read_without_decoding():
    assert (64, 64) in storage.heif_dimensions(SAMPLE.read_bytes())
    assert storage.heif_dimensions(_heif_with_size(8064, 6048)) == [(8064, 6048)]
    assert storage.heif_dimensions(b"\0\0\0\x08junk") == []


def test_huge_heic_rejected_before_decoding(monkeypatch):
    """Riesige HEIC-Bilder werden anhand der Kopfdaten abgelehnt, heif-convert läuft gar nicht erst."""
    monkeypatch.setattr(storage, "heif_available", lambda: True)

    def no_decode(*a, **kw):
        raise AssertionError("heif-convert darf nicht aufgerufen werden")

    monkeypatch.setattr(storage.subprocess, "run", no_decode)
    with pytest.raises(UnsupportedFile, match="zu groß"):
        normalize_upload(_heif_with_size(10000, 6000), "image/heic")  # 60 MP
    with pytest.raises(UnsupportedFile, match="gelesen"):
        normalize_upload(_heif_with_size(0, 0)[:40], "image/heic")  # ohne ispe
    # 48-MP-Handyfotos (8064×6048) bleiben erlaubt
    storage.check_heif_size(_heif_with_size(8064, 6048))


def test_pixel_limit_consistent():
    assert storage.MAX_PIXELS == 50_000_000 == Image.MAX_IMAGE_PIXELS
    big = io.BytesIO()
    Image.new("L", (8000, 7000)).save(big, "PNG")  # 56 MP
    with pytest.raises(UnsupportedFile, match="zu groß"):
        normalize_upload(big.getvalue(), "image/png")
