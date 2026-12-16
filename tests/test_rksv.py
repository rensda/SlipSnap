"""QR-Code österreichischer Registrierkassen (RKSV)."""
import io
import shutil

import pytest
import zxingcpp
from PIL import Image, ImageDraw

from app import rksv

CODE = "_R1-AT1_KASSE-01_4711_2026-12-01T10:11:12_12,30_1,50_0,00_0,00_0,00_q83X_5b9c_ZXhh_c2ln"


def qr_receipt(text=CODE, size=(1200, 2000), noise=(255, 255, 255)) -> Image.Image:
    img = Image.new("RGB", size, noise)
    d = ImageDraw.Draw(img)
    for y in range(80, 1100, 40):
        d.rectangle([100, y, 900, y + 12], fill=(60, 60, 60))  # "Textzeilen"
    qr = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode).to_image(scale=6)
    m = memoryview(qr)
    img.paste(Image.frombytes("L", (m.shape[1], m.shape[0]), m.tobytes()).convert("RGB"), (350, 1300))
    return img


def jpeg(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def test_parse():
    r = rksv.parse(CODE)
    assert r == {"cash_register": "KASSE-01", "receipt_no": "4711", "datetime": "2026-12-01T10:11:12",
                 "date": "2026-12-01", "amount": "13.80",
                 "vat": {"Normal (20 %)": "12.30", "Ermäßigt 1 (10 %)": "1.50"}}
    assert rksv.parse("https://example.com") is None
    assert rksv.parse(CODE[1:]) is None
    assert rksv.parse(CODE.replace("2026-12-01T10:11:12", "gestern")) is None
    assert rksv.parse(CODE.replace("12,30", "12.30")) is None
    assert rksv.parse("_R1-AT1_K_1_2026-12-01T10:11:12_1,00") is None
    assert rksv.parse(CODE.replace("12,30", "-12,30"))["amount"] == "-10.80"  # Storno


def test_scan_photo_and_pdf():
    assert rksv.scan([("image/jpeg", jpeg(qr_receipt()))])["receipt_no"] == "4711"
    big = qr_receipt(size=(3000, 4000))
    assert rksv.scan([("image/jpeg", jpeg(big))])["amount"] == "13.80"
    assert rksv.scan([("image/jpeg", jpeg(Image.new("RGB", (800, 800), "white")))]) is None
    if shutil.which("pdftoppm"):
        buf = io.BytesIO()
        qr_receipt().save(buf, "PDF", resolution=150)
        assert rksv.scan([("application/pdf", buf.getvalue())])["date"] == "2026-12-01"


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract fehlt")
def test_qr_values_win_and_detect_duplicates(app, admin):
    def up(img):
        r = admin.client.post("/api/docs", data={"visibility": "shared"},
                              files=[("files", ("bon.jpg", jpeg(img), "image/jpeg"))])
        assert r.status_code == 200, r.text
        return r.json()["id"]

    a = up(qr_receipt())
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{a}").json()
    assert d["meta"]["doc_date"] == "2026-12-01" and d["meta"]["amount"] == "13.80"
    assert d["meta"]["rksv"]["receipt_no"] == "4711" and d["meta"]["doc_type"] == "Kassenbon"
    # Anderes Foto desselben Belegs → Duplikat über Kasse + Belegnummer
    b = up(qr_receipt(noise=(250, 248, 240)))
    app.state.ctx.ocr.wait(120)
    assert [x["id"] for x in admin.client.get(f"/api/docs/{b}").json()["duplicates"]] == [a]
