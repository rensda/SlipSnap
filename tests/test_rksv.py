"""QR-Code österreichischer Registrierkassen (RKSV)."""
import io
import shutil
from datetime import date

import pytest
import zxingcpp
from PIL import Image, ImageDraw

from app import rksv

CODE = "_R1-AT1_KASSE-01_4711_2026-12-01T10:11:12_12,30_1,50_0,00_0,00_0,00_q83X_5b9c_ZXhh_c2ln"


def qr_receipt(text=CODE, size=(1200, 2000), noise=(255, 255, 255), fmt=zxingcpp.BarcodeFormat.QRCode,
               scale=6) -> Image.Image:
    img = Image.new("RGB", size, noise)
    d = ImageDraw.Draw(img)
    for y in range(80, 1100, 40):
        d.rectangle([100, y, 900, y + 12], fill=(60, 60, 60))  # "Textzeilen"
    qr = zxingcpp.create_barcode(text, fmt).to_image(scale=scale)
    m = memoryview(qr)
    code = Image.frombytes("L", (m.shape[1], m.shape[0]), m.tobytes()).convert("RGB")
    if code.height < 40:  # Strichcode: auf lesbare Höhe strecken
        code = code.resize((code.width, 160))
    img.paste(code, (min(350, max(0, (size[0] - code.width) // 2)), 1300))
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


def test_impossible_amount_is_no_receipt():
    assert rksv.parse(CODE)["amount"] == "13.80"
    for amounts in ("12345678901234,00_0,00_0,00_0,00_0,00", "600000000,00_600000000,00_0,00_0,00_0,00"):
        assert rksv.parse("_".join(CODE.split("_")[:5]) + f"_{amounts}_x") is None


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
def test_qr_values_win(app, admin):
    def up(img):
        r = admin.client.post("/api/docs", data={"visibility": "shared"},
                              files=[("files", ("bon.jpg", jpeg(img), "image/jpeg"))])
        assert r.status_code == 200, r.text
        return r.json()["id"]

    a = up(qr_receipt())
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{a}").json()
    assert d["meta"]["extracted"]["date"] == "2026-12-01" and d["meta"]["amount"] == "13.80"
    assert d["meta"]["doc_date"] == date.today().isoformat()  # auch der QR-Code ändert das Datum eines Fotos nicht
    assert d["meta"]["rksv"]["receipt_no"] == "4711" and d["meta"]["doc_type"] == "Kassenbon"
    # Anderes Foto desselben Belegs: kein Hinweis, nur gleiche Datei zählt (Renes Vorgabe)
    b = up(qr_receipt(noise=(250, 248, 240)))
    app.state.ctx.ocr.wait(120)
    assert [x["id"] for x in admin.client.get(f"/api/docs/{b}").json()["duplicates"]] == []


def test_scan_closeup_photo():
    # Nur der QR-Code formatfüllend fotografiert (wenn er auf dem langen Bonfoto fehlt)
    closeup = qr_receipt().crop((300, 1250, 1000, 1950)).resize((3000, 3000))
    assert rksv.scan_image(closeup)["receipt_no"] == "4711"


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract fehlt")
def test_add_qr_later(app, admin):
    plain = Image.new("RGB", (1200, 2000), "white")
    ImageDraw.Draw(plain).rectangle([100, 100, 900, 112], fill=(60, 60, 60))
    r = admin.client.post("/api/docs", data={"visibility": "shared"},
                          files=[("files", ("bon.jpg", jpeg(plain), "image/jpeg"))])
    doc = r.json()["id"]
    app.state.ctx.ocr.wait(120)
    assert "rksv" not in admin.client.get(f"/api/docs/{doc}").json()["meta"]

    # Foto ohne Code: verständlicher Fehler, nichts geändert
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("file", ("qr.jpg", jpeg(plain), "image/jpeg"))])
    assert r.status_code == 422 and "Strichcode" in r.json()["detail"]

    # Vom Benutzer eingetragener Betrag bleibt, das Datum aus dem QR-Code ist bei Fotos nur ein Vorschlag
    today = date.today().isoformat()
    admin.client.patch(f"/api/docs/{doc}", json={"amount": "99,00"})
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("file", ("qr.jpg", jpeg(qr_receipt()), "image/jpeg"))])
    assert r.status_code == 200, r.text
    m = r.json()["meta"]
    assert m["rksv"]["receipt_no"] == "4711" and m["doc_date"] == today and m["amount"] == "99.00"
    assert m["doc_type"] == "Kassenbon" and (m["extracted"]["date"], m["extracted"]["amount"]) == ("2026-12-01", "13.80")
    assert r.json()["pages"] == admin.client.get(f"/api/docs/{doc}").json()["pages"]  # Foto nicht gespeichert

    # „Text neu“ ohne Code auf den Seiten behält den ergänzten QR-Code
    admin.client.patch(f"/api/docs/{doc}", json={"amount": None})
    admin.client.post(f"/api/docs/{doc}/ocr")
    app.state.ctx.ocr.wait(120)
    m = admin.client.get(f"/api/docs/{doc}").json()["meta"]
    assert m["rksv"]["receipt_no"] == "4711" and m["amount"] == "13.80" and m["doc_date"] == today


def test_qr_fills_amount_hidden_as_impossible(app, admin, monkeypatch):
    """Einen früher falsch erkannten, jetzt als leer geltenden Betrag dürfen „Text neu“ und QR-Code ersetzen."""
    from app import ocr
    from test_docs import store_raw

    amount = {"amount": "12345678901234.00", "currency": "EUR"}
    doc = store_raw(app, {**amount, "extracted": dict(amount)})
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: "kein Betrag")
    monkeypatch.setattr(rksv, "scan", lambda contents: None)
    admin.client.post(f"/api/docs/{doc}/ocr")
    app.state.ctx.ocr.wait(30)
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("file", ("qr.jpg", jpeg(qr_receipt()), "image/jpeg"))])
    assert r.status_code == 200 and r.json()["meta"]["amount"] == "13.80"


def test_add_qr_needs_access(app, family):
    admin, anna = family
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("bon.jpg", jpeg(Image.new("RGB", (400, 400), "white")), "image/jpeg"))])
    doc = r.json()["id"]
    qr = [("file", ("qr.jpg", jpeg(qr_receipt()), "image/jpeg"))]
    assert anna.client.post(f"/api/docs/{doc}/rksv", files=qr).status_code == 404
    two = qr + [("file", ("b.jpg", jpeg(qr_receipt()), "image/jpeg"))]
    assert admin.client.post(f"/api/docs/{doc}/rksv", files=two).status_code == 400


def test_barcode_instead_of_qr(app, admin):
    """Manche Kassen drucken statt des QR-Codes einen Strichcode."""
    bar = qr_receipt(size=(3000, 2000), fmt=zxingcpp.BarcodeFormat.Code128, scale=2)
    assert rksv.scan([("image/jpeg", jpeg(bar))])["receipt_no"] == "4711"

    r = admin.client.post("/api/docs", data={"visibility": "shared"},
                          files=[("files", ("bon.jpg", jpeg(Image.new("RGB", (400, 400), "white")), "image/jpeg"))])
    doc = r.json()["id"]
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("file", ("c.jpg", jpeg(bar), "image/jpeg"))])
    assert r.status_code == 200, r.text
    assert r.json()["meta"]["rksv"]["amount"] == "13.80"
    # Strichcode des Händlers (z. B. für den Umtausch) ohne Kassendaten: Inhalt wird genannt
    ean = qr_receipt("9001234567896", fmt=zxingcpp.BarcodeFormat.EAN13, scale=4)
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("file", ("e.jpg", jpeg(ean), "image/jpeg"))])
    assert r.status_code == 422 and "9001234567896" in r.json()["detail"]
