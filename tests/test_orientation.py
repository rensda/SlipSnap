"""Quer oder kopfstehend fotografierte Bons werden beim Speichern aufrecht gedreht."""
import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from app import ocr
from app.storage import normalize_upload

needs_rapid = pytest.mark.skipif(ocr._rapid() is None, reason="RapidOCR fehlt")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
LINES = ["BILLA AG Filiale 1010", "Erika Muster Strasse 54", "Datum 01.12.2026 Zeit 10:30",
         "Eistee Zitrone       0,59", "Eistee Pfirsich      0,59", "Pfandartikel         0,25",
         "Drachenfrucht        1,59", "SUMME EUR            3,02", "Gegeben MC           3,02",
         "Kundenbeleg Debit Mastercard"]


def receipt() -> Image.Image:
    try:
        font = ImageFont.truetype(FONT, 34)
    except OSError:
        pytest.skip("Schrift fehlt")
    img = Image.new("RGB", (800, 1200), (245, 244, 238))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(LINES):
        d.text((50, 80 + i * 100), line, fill=(25, 25, 25), font=font)
    return img


@needs_rapid
@pytest.mark.parametrize("turned", [0, 90, 180, 270])
def test_orientation(turned):
    # um `turned` gedreht fotografiert -> zurück um (360 - turned)
    assert ocr.orientation(receipt().rotate(turned, expand=True)) == (360 - turned) % 360


@needs_rapid
def test_blank_or_unclear_left_alone():
    assert ocr.orientation(Image.new("RGB", (900, 1200), "white")) == 0
    assert ocr.orientation(Image.effect_noise((900, 900), 80).convert("RGB")) == 0


@needs_rapid
def test_upload_of_sideways_receipt_is_upright():
    buf = io.BytesIO()
    receipt().rotate(90, expand=True).save(buf, "JPEG", quality=92)
    data, _, _ = normalize_upload(buf.getvalue(), "image/jpeg")
    img = Image.open(io.BytesIO(data))
    assert img.height > img.width
    assert ocr.orientation(img) == 0
    assert "3,02" in ocr.rapid_text(img)


def test_without_rapid_nothing_turns(monkeypatch):
    monkeypatch.setattr(ocr, "_rapid", lambda: None)
    assert ocr.orientation(Image.new("RGB", (800, 1200), "white")) == 0


@needs_rapid
def test_rerun_ocr_turns_stored_sideways_receipt(admin, app, monkeypatch):
    """Vor der Lage-Erkennung gespeicherte Belege: „Text neu“ dreht das gespeicherte Bild."""
    buf = io.BytesIO()
    receipt().rotate(90, expand=True).save(buf, "JPEG", quality=92)
    monkeypatch.setattr(ocr, "orientation", lambda img: 0)  # wie ein alter Upload: quer gespeichert
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("bon.jpg", buf.getvalue(), "image/jpeg"))])
    assert r.status_code == 200, r.text
    doc_id = r.json()["id"]
    app.state.ctx.ocr.wait(120)
    page = Image.open(io.BytesIO(admin.client.get(f"/api/docs/{doc_id}/pages/1").content))
    assert page.width > page.height
    monkeypatch.undo()

    assert admin.client.post(f"/api/docs/{doc_id}/ocr").status_code == 200
    app.state.ctx.ocr.wait(120)
    page = Image.open(io.BytesIO(admin.client.get(f"/api/docs/{doc_id}/pages/1").content))
    assert page.height > page.width
    thumb = Image.open(io.BytesIO(admin.client.get(f"/api/docs/{doc_id}/pages/1", params={"thumb": 1}).content))
    assert thumb.height > thumb.width
    d = admin.client.get(f"/api/docs/{doc_id}").json()
    assert d["ocr_status"] == "done" and "3,02" in d["text"]
