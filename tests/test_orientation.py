"""Quer oder kopfstehend fotografierte Bons werden beim Speichern aufrecht gedreht."""
import io
import shutil
from types import SimpleNamespace

import numpy as np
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


class FakeEngine:
    """Statt RapidOCR: merkt sich die Bildgrößen und meldet die dunkle Fläche als einzige Textstelle."""

    def __init__(self):
        self.sizes: list[tuple[int, int]] = []

    def __call__(self, bgr, **_):
        h, w = bgr.shape[:2]
        self.sizes.append((w, h))
        ys, xs = np.nonzero(bgr[:, :, 0] < 128)
        if not len(xs):
            return SimpleNamespace(boxes=None, txts=None)
        x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        return SimpleNamespace(boxes=np.array([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]], dtype=float), txts=("Text",))


@pytest.fixture
def engine(monkeypatch):
    fake = FakeEngine()
    monkeypatch.setattr(ocr, "_rapid", lambda: fake)
    return fake


@pytest.mark.parametrize("size", [(3000, 1), (1, 3000), (31, 1200)])
def test_upload_of_a_thin_line_needs_little_memory(engine, size):
    """Z. B. die Trennlinie einer Mail: sie darf den Import der Rechnung daneben nicht verhindern."""
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, "PNG")
    assert normalize_upload(buf.getvalue(), "image/png")[1] == "image/jpeg"
    assert engine.sizes and all(max(s) <= 8 * min(s) for s in engine.sizes)


@pytest.mark.parametrize("size", [(32, 1280), (1280, 32), (1, 3000), (3000, 1), (400, 40000)])
def test_narrow_images_are_padded_for_rapidocr(engine, size):
    """RapidOCR vergrößert die kurze Seite auf 736 Punkte: ein schmaler Streifen würde sonst viele GB belegen."""
    img = Image.new("RGB", size, "white")
    ocr.orientation(img)
    ocr.rapid_text(img)
    ocr.text_boxes(img)
    ocr._read_score(engine, img)
    assert len(engine.sizes) == 5  # rapid_text liest ohne Betrag ein zweites Mal
    for w, h in engine.sizes:
        assert max(w, h) <= 8 * min(w, h) and max(w, h) <= max(size)
        assert w * h <= 4_000_000


@pytest.mark.parametrize("size, mark", [((400, 1200), (100, 300, 200, 330)), ((100, 1200), (20, 1100, 80, 1150)),
                                        ((400, 9000), (90, 8100, 270, 8190)), ((9000, 400), (8100, 90, 8190, 270))])
def test_text_boxes_match_the_original_image(engine, size, mark):
    img = Image.new("RGB", size, "white")
    img.paste("black", mark)
    (box,) = ocr.text_boxes(img)
    x0, y0, x1, y1 = mark
    assert np.abs(box - [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).max() <= 5, box


@pytest.mark.skipif(not shutil.which("pdftoppm"), reason="Poppler fehlt")
def test_narrow_pdf_page_is_padded_for_rapidocr(engine, monkeypatch):
    from pypdf import PdfWriter

    monkeypatch.setattr(ocr, "available", lambda: False)  # ohne Tesseract-Lesarten
    w = PdfWriter()
    w.add_blank_page(25, 3000)
    buf = io.BytesIO()
    w.write(buf)
    ocr.pdf_text(buf.getvalue())
    assert engine.sizes and all(max(s) <= 8 * min(s) for s in engine.sizes)
