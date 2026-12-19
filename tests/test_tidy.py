"""Bonfotos begradigen und zuschneiden."""
import io

import numpy as np
from PIL import Image, ImageDraw

from app import tidy
from app.storage import normalize_upload


def receipt_on_table(angle=0.0):
    r = Image.new("RGB", (500, 900), (245, 245, 240))
    d = ImageDraw.Draw(r)
    for y in range(40, 860, 30):
        d.rectangle([30, y, 30 + (y * 7) % 400 + 40, y + 10], fill=(30, 30, 30))
    table = Image.new("RGB", (1600, 1200), (70, 60, 50))
    table.paste(r.rotate(angle, expand=True, fillcolor=(70, 60, 50)), (500, 100))
    return table


def test_crop_and_deskew():
    for angle in (0, 4, -7):
        out = tidy.tidy(receipt_on_table(angle))
        assert 480 <= out.width <= 560 and 870 <= out.height <= 960, (angle, out.size)
        assert tidy._angle(np.asarray(out.convert("L"))) == 0.0


def test_leaves_unclear_photos_alone():
    page = Image.new("RGB", (1200, 1600), (250, 250, 250))
    ImageDraw.Draw(page).rectangle([100, 100, 300, 120], fill=0)
    assert tidy.tidy(page).size == (1200, 1600)
    noise = Image.effect_noise((900, 900), 80).convert("RGB")
    assert tidy.tidy(noise).size == (900, 900)
    dark = Image.new("RGB", (800, 600), (20, 20, 20))
    assert tidy.tidy(dark).size == (800, 600)


def test_upload_is_tidied():
    buf = io.BytesIO()
    receipt_on_table(5).save(buf, "JPEG", quality=90)
    data, mime, thumb = normalize_upload(buf.getvalue(), "image/jpeg")
    img = Image.open(io.BytesIO(data))
    assert mime == "image/jpeg" and img.width < 700 and img.height < 1000


def test_small_images_unchanged():
    img = Image.new("RGB", (64, 48), "black")
    img.paste((255, 255, 255), (10, 5, 40, 45))
    assert tidy.tidy(img) is img


def test_crop_keeps_detected_text():
    """Text im Schatten (dunkler als die Otsu-Schwelle) darf beim Zuschneiden nicht wegfallen."""
    img = receipt_on_table(0)
    plain = tidy.tidy(img)
    # ein Preis rechts neben dem erkannten Beleg, z. B. im Schatten
    kept = tidy.tidy(img, detect=lambda im: [(1100, 500, 1180, 530)])
    assert kept.width > plain.width + 100
    # riesige „Boxen“ (Muster, Kanten) zählen nicht als Text
    assert tidy.tidy(img, detect=lambda im: [(0, 0, 1500, 1100)]).size == plain.size
    # Detektor-Fehler: lieber gar nicht zuschneiden
    def broken(im):
        raise RuntimeError("kaputt")
    assert tidy.tidy(img, detect=broken).size == img.size
