"""PDF- und ZIP-Export: gespeicherter Text statt neuer Texterkennung, ein einzelnes PDF byte-gleich."""
import io
import zipfile

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject

from app import crypto, export
from app.ai_vision import AI_TEXT_MARK
from app.routes_docs import _aad
from conftest import jpeg_bytes


def text_pdf(*texts: str) -> bytes:
    """PDF mit einer Seite je Text."""
    w, n = PdfWriter(), NameObject
    font = DictionaryObject({n("/Type"): n("/Font"), n("/Subtype"): n("/Type1"), n("/BaseFont"): n("/Helvetica")})
    for t in texts:
        page = w.add_blank_page(300, 300)
        content = StreamObject()
        content.set_data(f"BT /F 12 Tf 20 200 Td ({t}) Tj ET".encode())
        page[n("/Contents")] = w._add_object(content)
        page[n("/Resources")] = DictionaryObject({n("/Font"): DictionaryObject({n("/F"): font})})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def page_texts(pdf: bytes) -> list[str]:
    return [p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages]


@pytest.fixture
def no_reading(monkeypatch):
    def fail(data):
        raise AssertionError("Foto wird nochmals gelesen")
    monkeypatch.setattr(export, "_image_pdf", fail)


def test_photo_uses_stored_text(no_reading):
    photo = jpeg_bytes()
    text = "BÄCKEREI (Müller) \\ Söhne\nRačun ５,90 €\n" + "sehr lange Zeile " * 20 + "\nSUMME 14,30"
    pdf = export.build_pdf([("image/jpeg", photo)], title="Bon", text=text)
    page = PdfReader(io.BytesIO(pdf)).pages[0]
    assert photo in pdf  # Bild unverändert, nicht neu komprimiert
    assert (page.mediabox.width, page.mediabox.height) == (800 * 72 / 200, 1200 * 72 / 200)
    assert page.images[0].image.size == (800, 1200)
    lines = page.extract_text().splitlines()
    assert lines[:2] == ["BÄCKEREI (Müller) \\ Söhne", "Racun 5,90 €"] and lines[-1] == "SUMME 14,30"


def test_each_page_gets_its_own_text(no_reading):
    a, b = jpeg_bytes(unique=True), jpeg_bytes(unique=True)
    pdf2 = text_pdf("Garantie", "Bedingungen")
    text = "Foto eins\n\f\nGarantie\n\fBedingungen\n\f\nFoto zwei"
    out = page_texts(export.build_pdf([("image/jpeg", a), ("application/pdf", pdf2), ("image/jpeg", b)], text=text))
    assert [t.strip() for t in out] == ["Foto eins", "Garantie", "Bedingungen", "Foto zwei"]


@pytest.mark.parametrize("text", [None, "Garantie\n\f\nFoto"])  # zweite PDF-Seite ohne Text: Zuordnung unsicher
def test_unclear_text_reads_photo_again(monkeypatch, text):
    read = []
    monkeypatch.setattr(export, "_image_pdf", lambda data: read.append(data) or text_pdf("neu gelesen"))
    photo = jpeg_bytes()
    out = page_texts(export.build_pdf([("application/pdf", text_pdf("Garantie", "")), ("image/jpeg", photo)], text=text))
    assert read == [photo] and [t.strip() for t in out] == ["Garantie", "", "neu gelesen"]


def _set_text(app, person, doc_id: str, text: str, status: str = "done") -> None:
    ctx = app.state.ctx
    with ctx.db.transaction() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        key = ctx.family_key if row["visibility"] == "shared" else \
            ctx.sessions.get(person.client.cookies.get("slipsnap_sid")).user_key
        dek = crypto.decrypt(key, row["wrapped_key"], _aad(doc_id, "key"))
        conn.execute("UPDATE documents SET ocr_text=?, ocr_status=? WHERE id=?",
                     (crypto.encrypt(dek, text.encode(), _aad(doc_id, "text")), status, doc_id))


def test_export_routes_use_stored_text(app, admin, monkeypatch):
    doc_id = admin.upload("private", title="Bon").json()["id"]
    app.state.ctx.ocr.wait(60)
    _set_text(app, admin, doc_id, "Lokaler Text" + AI_TEXT_MARK + "Text der KI")
    monkeypatch.setattr(export, "_image_pdf", lambda data: text_pdf("neu gelesen"))
    r = admin.client.get(f"/api/docs/{doc_id}/export.pdf")
    assert page_texts(r.content) == ["Lokaler Text"]
    z = zipfile.ZipFile(io.BytesIO(admin.client.get("/api/docs/export.zip").content))
    assert page_texts(z.read(next(n for n in z.namelist() if n.endswith(".pdf")))) == ["Lokaler Text"]
    # noch nicht (neu) erkannt: Foto lesen
    _set_text(app, admin, doc_id, "alter Text", status="failed")
    assert page_texts(admin.client.get(f"/api/docs/{doc_id}/export.pdf").content)[0].strip() == "neu gelesen"


def test_single_pdf_is_passed_on_unchanged(admin):
    """Sonst wären Amts- und Handysignaturen ungültig und Formularfelder weg."""
    raw = text_pdf("Vertrag", "Seite 2")
    r = admin.client.post("/api/docs", data={"visibility": "shared", "title": "Vertrag"},
                          files=[("files", ("a.pdf", raw, "application/pdf"))])
    doc_id = r.json()["id"]
    for q in ("", "?download=true"):
        r = admin.client.get(f"/api/docs/{doc_id}/export.pdf{q}")
        assert r.content == raw and "Vertrag.pdf" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(admin.client.get("/api/docs/export.zip").content))
    assert z.read(next(n for n in z.namelist() if n.endswith("Vertrag.pdf"))) == raw
