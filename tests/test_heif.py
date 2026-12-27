"""HEIC/HEIF-Fotos (iPhone) werden über heif-convert (libheif) eingelesen."""
import functools
import io
import struct
import time
from pathlib import Path

import pytest
from PIL import Image

from app import limits, storage
from app.storage import UnsupportedFile, is_heif, normalize_upload
from conftest import jpeg_bytes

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


def test_heic_full_of_empty_boxes_is_refused_at_once():
    props = _box(b"ispe", bytes(4) + (64).to_bytes(4, "big") * 2) + _box(b"free", b"") * 1_000_000
    data = _box(b"ftyp", b"heic\0\0\0\0mif1heic") + _box(b"meta", bytes(4) + _box(b"iprp", _box(b"ipco", props)))
    start = time.perf_counter()
    with pytest.raises(UnsupportedFile):
        storage.check_heif_size(data)
    assert time.perf_counter() - start < 0.2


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


def _overlay_heif(width: int, height: int) -> bytes:
    """Kachel aus sample.heic (64×64) auf einer Leinwand width×height („iovl“). Die Leinwand steht nur in den
    Bilddaten, alle „ispe“-Kästen nennen 64×64."""
    data = SAMPLE.read_bytes()
    meta = next((b + 4, e) for k, b, e in storage._boxes(data, 0, len(data)) if k == b"meta")
    iprp = next((b, e) for k, b, e in storage._boxes(data, *meta) if k == b"iprp")
    ipco = next((b, e) for k, b, e in storage._boxes(data, *iprp) if k == b"ipco")
    hvcc = next(data[b:e] for k, b, e in storage._boxes(data, *ipco) if k == b"hvcC")
    hdlr = next(data[b:e] for k, b, e in storage._boxes(data, *meta) if k == b"hdlr")
    tile = next(data[b:e] for k, b, e in storage._boxes(data, 0, len(data)) if k == b"mdat")
    overlay = struct.pack(">BB4HIIii", 0, 1, 65535, 0, 0, 65535, width, height, 0, 0)

    ispe = _box(b"ispe", struct.pack(">III", 0, 64, 64))
    ipma = struct.pack(">IIHBBBHBB", 0, 2, 1, 2, 0x81, 0x02, 2, 1, 0x03)
    infe = [_box(b"infe", struct.pack(">IHH", 0x02000000, i, 0) + kind + b"\0") for i, kind in ((1, b"hvc1"), (2, b"iovl"))]
    ftyp = _box(b"ftyp", b"heic\0\0\0\0mif1heic")

    def head(start: int) -> bytes:
        iloc = struct.pack(">IHHHHHIIHHHII", 0, 0x4400, 2, 1, 0, 1, start, len(tile), 2, 0, 1, start + len(tile), len(overlay))
        return ftyp + _box(b"meta", bytes(4) + _box(b"hdlr", hdlr) + _box(b"pitm", struct.pack(">IH", 0, 2))
                           + _box(b"iloc", iloc) + _box(b"iinf", struct.pack(">IH", 0, 2) + b"".join(infe))
                           + _box(b"iref", bytes(4) + _box(b"dimg", struct.pack(">HHH", 2, 1, 1)))
                           + _box(b"iprp", _box(b"ipco", _box(b"hvcC", hvcc) + ispe + ispe) + _box(b"ipma", ipma)))

    return head(len(head(0)) + 8) + _box(b"mdat", tile + overlay)


@needs_heif
def test_huge_canvas_of_derived_image_hits_memory_limit(monkeypatch):
    """Die Leinwand abgeleiteter Bilder kennt nur heif-convert selbst, dort begrenzt sie der Speicher."""
    monkeypatch.setattr(limits, "run", functools.partial(limits.run, memory=300 * 1024 ** 2))
    small = _overlay_heif(256, 256)
    storage.check_heif_size(small)
    assert storage.open_image(small).size in ((64, 64), (256, 256))
    big = _overlay_heif(9000, 9000)
    storage.check_heif_size(big)
    with pytest.raises(UnsupportedFile, match="HEIC-Bild konnte nicht gelesen werden"):
        storage.open_image(big)


def _exif_flood(blocks: int) -> bytes:
    """JPEG mit vielen winzigen EXIF-Blöcken; Pillow braucht dafür quadratisch Zeit."""
    jpg = jpeg_bytes()
    return jpg[:2] + b"\xff\xe1\x00\x0c" b"Exif\0\0MM\0*" * blocks + jpg[2:] + bytes(40_000)


def test_jpeg_with_endless_exif_blocks_is_refused_quickly():
    from app import mail_import
    bad = _exif_flood(300_000)
    start = time.perf_counter()
    with pytest.raises(storage.UnsupportedFile):
        storage.open_image(bad)
    assert not mail_import._is_photo(bad)
    assert time.perf_counter() - start < 1
    ok = _exif_flood(3)  # mehrere Bilder in einer Datei (MPO) haben je einen Block
    assert storage.open_image(ok).size == (800, 1200) and mail_import._is_photo(ok)


def test_jpeg_with_endless_scans_is_refused_quickly():
    """Jeder Durchgang eines progressiven JPEGs hat 75 Byte, braucht bei großen Bildern aber 0,04 s."""
    buf = io.BytesIO()
    Image.new("RGB", (3000, 3000), "white").save(buf, "JPEG", progressive=True)
    jpg = buf.getvalue()
    assert not storage.jpeg_bomb(jpg) and storage.open_image(jpg).size == (3000, 3000)
    last = jpg.rindex(b"\xff\xda")
    bad = jpg[:last] + jpg[last:-2] * 3000 + jpg[-2:]
    start = time.perf_counter()
    with pytest.raises(UnsupportedFile):
        storage.open_image(bad)
    assert time.perf_counter() - start < 1
    assert not storage.jpeg_bomb(jpg + b"\xff\xda\0\x02" * 1000)  # Video hinter dem Bild (Motion Photo)


def test_unusual_image_formats_are_refused():
    buf = io.BytesIO()
    Image.new("RGB", (600, 600), "white").save(buf, "PPM")
    with pytest.raises(UnsupportedFile):
        storage.open_image(buf.getvalue())
    for fmt in ("PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF"):
        buf = io.BytesIO()
        Image.new("RGB", (600, 600), "white").save(buf, fmt)
        assert storage.open_image(buf.getvalue()).size == (600, 600), fmt
