"""Fotos bekommen den Tag, an dem sie gespeichert werden, nie das von der Texterkennung gelesene Datum (Renes Vorgabe):
Verlesene Ziffern im Jahr sortierten Belege von heute Jahre zurück."""
from datetime import date

import pytest

from app import extract, ocr, rksv
from app.routes_docs import store_document
from conftest import jpeg_bytes
from test_ocr import text_pdf

MISREAD = "2020-12-01"


@pytest.fixture
def misread(monkeypatch):
    """Die Texterkennung liest das falsche Jahr."""
    found = {"merchant": "SPAR", "date": MISREAD, "amount": "4.28", "currency": "EUR", "doc_type": "Kassenbon", "items": []}
    monkeypatch.setattr(ocr, "recognize", lambda contents, **_: "SPAR\nSUMME 4,28\n01.12.2020")
    monkeypatch.setattr(extract, "extract", lambda text, people=(): dict(found, items=[]))
    monkeypatch.setattr(rksv, "scan", lambda contents: None)
    return found


def photo():
    return "bon.jpg", jpeg_bytes(unique=True), "image/jpeg"


def pdf():
    return "r.pdf", text_pdf("Rechnung vom 01.12.2020"), "application/pdf"


def send(app, person, *files, **fields):
    r = person.client.post("/api/docs", data={"visibility": "shared", **fields}, files=[("files", f) for f in files or [photo()]])
    assert r.status_code == 200, r.text
    return r.json(), read(app, person, r.json()["id"])


def read(app, person, doc_id):
    app.state.ctx.ocr.wait(60)
    return person.client.get(f"/api/docs/{doc_id}").json()["meta"]


@pytest.mark.parametrize("origin", ["camera", "photo", "share"])
def test_photo_gets_today(app, admin, misread, origin):
    first, m = send(app, admin, origin=origin)
    today = date.today().isoformat()
    assert first["meta"]["doc_date"] == today  # sofort, nicht erst nach der Texterkennung
    assert m["doc_date"] == today
    assert (m["merchant"], m["amount"]) == ("SPAR", "4.28")  # alles andere weiter aus der Texterkennung
    assert m["extracted"]["date"] == MISREAD  # als Vorschlag für ältere Belege


def test_shortcut_photo_gets_today(app, admin, misread):
    token = admin.client.post("/api/upload-token").json()["token"]
    r = admin.client.post("/api/inbox", headers={"Authorization": f"Bearer {token}"},
                          files=[("files", ("IMG_1.jpg", jpeg_bytes(unique=True), "image/jpeg"))])
    assert r.status_code == 200, r.text
    assert read(app, admin, r.json()["id"])["doc_date"] == date.today().isoformat()


def test_reread_keeps_the_date(app, admin, misread):
    """Auch wenn zuerst das richtige Datum erkannt wurde und „Text neu“ sich dann verliest."""
    today = misread["date"] = date.today().isoformat()
    doc, _ = send(app, admin)
    misread["date"] = MISREAD
    assert admin.client.post(f"/api/docs/{doc['id']}/ocr").status_code == 200
    m = read(app, admin, doc["id"])
    assert (m["doc_date"], m["extracted"]["date"]) == (today, MISREAD)


def test_own_date_stays(app, admin, misread):
    assert send(app, admin, doc_date="2026-11-30")[1]["doc_date"] == "2026-11-30"


def test_pdf_and_mail_keep_the_recognized_date(app, admin, misread):
    """Rechnungen als PDF oder per E-Mail kommen oft Tage später: Dort zählt weiter das Datum im Dokument."""
    assert send(app, admin, pdf())[1]["doc_date"] == MISREAD
    c = app.state.ctx
    doc_id, _ = store_document(c, 1, "shared", c.family_key, [((jpeg_bytes(unique=True), "image/jpeg", None), "r.jpg", "h1")],
                               {}, source="mail", origin="mail")
    assert read(app, admin, doc_id)["doc_date"] == MISREAD


@pytest.mark.parametrize("files, expected", [((photo, pdf), None), ((pdf, photo), MISREAD)])
def test_first_page_decides(app, admin, misread, files, expected):
    assert send(app, admin, *(f() for f in files))[1]["doc_date"] == (expected or date.today().isoformat())


def test_qr_code_added_later_keeps_the_date(app, admin, misread, monkeypatch):
    """Auch wenn die Texterkennung zufällig das heutige Datum gelesen hat."""
    today = misread["date"] = date.today().isoformat()
    doc, _ = send(app, admin)
    code = "_R1-AT1_KASSE1_4711_2026-12-01T10:11:12_13,80_0,00_0,00_0,00_0,00_x_y_z_s"
    monkeypatch.setattr(rksv, "read_codes", lambda img: [code])
    r = admin.client.post(f"/api/docs/{doc['id']}/rksv", files=[("file", photo())])
    assert r.status_code == 200, r.text
    m = r.json()["meta"]
    assert (m["doc_date"], m["extracted"]["date"], m["amount"]) == (today, "2026-12-01", "13.80")
