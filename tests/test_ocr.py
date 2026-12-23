import functools
import io
import shutil
import subprocess
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from app import export, limits, ocr
from conftest import jpeg_bytes

needs_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract fehlt")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def receipt_image() -> bytes:
    img = Image.new("RGB", (900, 1500), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(FONT, 42)
    except OSError:
        pytest.skip("Schrift fehlt")
    lines = ["SPAR Wien Mitte", "", "Milch           1,29", "Butter          2,99", "", "SUMME EUR       4,28", "", "Datum 14.11.2026"]
    for i, line in enumerate(lines):
        d.text((60, 80 + i * 90), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    return buf.getvalue()


@needs_tesseract
def test_ocr_image_reads_text():
    text = ocr.ocr_image(receipt_image())
    assert "SPAR" in text and "4,28" in text


def test_tesseract_uses_one_thread(monkeypatch, tmp_path):
    """Mehrere Tesseract-Threads blockieren einander, sobald andere Programme rechnen."""
    from app import export

    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    limits = []
    which = shutil.which
    monkeypatch.setattr(ocr.shutil, "which", lambda name: name if name == "tesseract" else which(name))

    def run(cmd, **kw):
        limits.append((kw.get("env") or {}).get("OMP_THREAD_LIMIT"))
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(ocr.subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        ocr._tesseract(tmp_path / "x.png", "3")
    # Export: eine Seite, deren Erkennung zu lange dauert, kommt ohne Textebene ins PDF
    pages = PdfReader(io.BytesIO(export.build_pdf([("image/jpeg", receipt_image())] * 2))).pages
    assert len(pages) == 2 and all(len(p.images) == 1 for p in pages)
    assert limits == ["1", "1", "1"]


@needs_tesseract
def test_document_gets_ocr_and_fields(admin, app):
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("bon.jpg", receipt_image(), "image/jpeg"))])
    assert r.status_code == 200, r.text
    doc_id = r.json()["id"]
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{doc_id}").json()
    assert d["ocr_status"] == "done"
    assert "SPAR" in d["text"]
    assert d["meta"]["title"] == "SPAR"
    assert d["meta"]["amount"] == "4.28"
    assert d["meta"]["extracted"]["date"] == "2026-11-14"
    assert d["meta"]["doc_type"] == "Kassenbon"
    # Volltextsuche findet den Beleg über den erkannten Text
    assert [x["id"] for x in admin.client.get("/api/docs", params={"q": "butter"}).json()["documents"]] == [doc_id]
    assert admin.client.get("/api/docs", params={"q": "kaviar"}).json()["documents"] == []


@needs_tesseract
def test_user_values_are_not_overwritten(admin, app):
    r = admin.client.post("/api/docs", data={"visibility": "shared", "title": "Mein Titel", "doc_date": "2026-01-02",
                                             "doc_type": "Garantie"},
                          files=[("files", ("bon.jpg", receipt_image(), "image/jpeg"))])
    app.state.ctx.ocr.wait(120)
    m = admin.client.get(f"/api/docs/{r.json()['id']}").json()["meta"]
    assert (m["title"], m["doc_date"], m["doc_type"]) == ("Mein Titel", "2026-01-02", "Garantie")
    assert m["extracted"]["merchant"] == "SPAR"


@needs_tesseract
def test_text_pdf_and_thumbnail(admin, app):
    pdf = text_pdf("Rechnung Nr. 5 Rechnungsbetrag 99,90 EUR vom 01.12.2026")
    r = admin.client.post("/api/docs", data={"visibility": "private"}, files=[("files", ("r.pdf", pdf, "application/pdf"))])
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{r.json()['id']}").json()
    assert d["meta"]["amount"] == "99.90" and d["meta"]["doc_type"] == "Rechnung"
    if shutil.which("pdftoppm"):
        assert d["pages"][0]["has_thumb"] is True


def test_private_ocr_text_is_encrypted(admin, app, settings):
    r = admin.upload("private", notes="")
    app.state.ctx.ocr.wait(120)
    from app.db import is_plain_sqlite
    assert not is_plain_sqlite(settings.db_path)


def text_pdf(text: str) -> bytes:
    """Minimales PDF mit eingebettetem Text (Helvetica)."""
    stream = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.mark.skipif(not (ocr.available() and shutil.which("pdftoppm")), reason="Tesseract/Poppler fehlt")
def test_pdf_with_logo_image_gets_merchant():
    """Text-PDF, bei dem der Händler nur als Logo-Bild (weiß auf schwarz) oben steht."""
    from app.extract import find_merchant

    data = (Path(__file__).parent / "fixtures_logo_bon.pdf").read_bytes()
    text = ocr.pdf_text(data)
    assert "SUMME" in text
    assert find_merchant(text) == "EUROSPAR"


def shadowed_receipt() -> bytes:
    """Bon mit schrägem Schatten über der Betragsspalte (wie ein Handyfoto bei Tischlampe)."""
    import numpy as np

    img = Image.open(io.BytesIO(receipt_image())).convert("L")
    a = np.asarray(img, dtype=np.float32)
    h, w = a.shape
    yy, xx = np.mgrid[0:h, 0:w]
    shade = 1 - 0.5 * np.clip((xx / w * 1.6 - yy / h * 0.6 - 0.3) * 3, 0, 1)
    out = Image.fromarray(np.clip(a * shade, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def test_flatten_removes_shadow():
    from app.ocr import _flatten

    img = Image.open(io.BytesIO(shadowed_receipt())).convert("L")
    flat = _flatten(img)
    w, h = flat.size
    # Papier links (hell) und rechts im Schatten soll nach dem Ausgleich gleich hell sein
    left, right = flat.crop((5, h // 3, 40, h // 3 + 40)), flat.crop((w - 40, h // 3, w - 5, h // 3 + 40))
    mean = lambda im: sum(im.tobytes()) / (im.width * im.height)  # noqa: E731
    assert abs(mean(left) - mean(right)) < 15


@needs_tesseract
def test_ocr_reads_shadowed_receipt():
    from app import extract

    found = extract.extract(ocr.ocr_image(shadowed_receipt()))
    assert found["merchant"] == "SPAR"
    assert found["amount"] == "4.28"
    assert found["date"] == "2026-11-14"


def test_complete_takes_missing_fields_from_other_reading():
    from app import extract

    text = ocr._complete("TandlB KG\n5 besant 47,30\nBorn 03-12-3026 9:40", "TandlB KG\nGesamt 47.3\nBon 03-12-2026 9:40")
    found = extract.extract(text)
    assert (found["merchant"], found["date"], found["amount"]) == ("TandlB KG", "2026-12-03", "47.30")


def test_vote_date_prefers_majority():
    readings = ["A\nDatum 14.12.2020", "A\nDatum 14.12.2026", "A\nDatum: 14.12.2026"]
    assert "14.12.2026" in ocr._vote_date(readings)


def test_short_amounts_are_not_turned_upside_down(monkeypatch):
    """Die Lagekorrektur je Zeile dreht kurze Beträge auf den Kopf – sie läuft nur, wenn gar kein Betrag lesbar ist."""
    from types import SimpleNamespace

    import numpy as np

    upright = {}

    def engine(img, use_det, use_cls, use_rec):
        lines = upright[use_cls]
        boxes = np.array([[[10, 40 * i], [300, 40 * i], [300, 40 * i + 30], [10, 40 * i + 30]] for i in range(len(lines))])
        return SimpleNamespace(boxes=boxes if lines else None, txts=lines)
    monkeypatch.setattr(ocr, "_rapid", lambda: engine)
    page = Image.new("RGB", (400, 400), "white")
    upright.update({True: ("Eisdiele", "66'0"), False: ("Eisdiele", "0,99 €")})
    assert ocr.rapid_text(page) == "Eisdiele\n0,99 €"
    # kopfstehende Seite: ohne Korrektur kaum etwas lesbar
    upright.update({True: ("Milch 1,29", "Summe 1,29"), False: ("6Z'L",)})
    assert ocr.rapid_text(page) == "Milch 1,29\nSumme 1,29"
    # Brief ohne Beträge: die erste Lesart bleibt
    upright.update({True: ("Sehr geehrte Damen",), False: ("Sehr geehrte Damen und Herren",)})
    assert ocr.rapid_text(page) == "Sehr geehrte Damen und Herren"


needs_poppler = pytest.mark.skipif(not (shutil.which("pdftoppm") and shutil.which("pdftotext")), reason="Poppler fehlt")


def text_bomb(length: int, times: int) -> bytes:
    """PDF mit harmloser Seite 1; auf Seite 2 zeichnet ein kleines Formular `times`-mal ein Wort mit `length` Zeichen."""
    def stream(content: bytes, entries: bytes = b"") -> bytes:
        packed = zlib.compress(content, 9)
        return b"<< %s /Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream" % (entries, len(packed), packed)

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 6 0 R /Resources << /Font << /F 5 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400000 8000] /Contents 7 0 R /Resources << /XObject << /X 8 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        stream(b"BT /F 12 Tf 10 700 Td (Rechnung) Tj ET"),
        stream(b"\n".join(b"q 1 0 0 1 0 %d cm /X Do Q" % (i % 700 * 10) for i in range(times))),
        stream(b"BT /F 8 Tf 3 Tr 1 0 0 1 20 20 Tm (%s) Tj ET" % (b"R" * length),  # unsichtbar: Rendern bleibt schnell
               b"/Type /XObject /Subtype /Form /BBox [0 0 1000000 100000] /Resources << /Font << /F 5 0 R >> >>"),
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    table = b"".join(b"%010d 00000 n \n" % off for off in offsets)
    return out + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, table, len(objs) + 1, len(out))


@needs_poppler
def test_pdf_text_bomb_hits_memory_limit(monkeypatch):
    """Rund 1 KB PDF, für das pdftotext ohne Grenze etwa 550 MB belegt (beliebig steigerbar)."""
    monkeypatch.setattr(limits, "run", functools.partial(limits.run, memory=300 * 1024 ** 2))
    monkeypatch.setattr(ocr, "ocr_image", lambda data: "aus dem Seitenbild")
    pdf = text_bomb(60_000, 100)
    assert len(pdf) < 2000
    text = ocr.pdf_text(pdf)
    assert len(text) < 100 and text.startswith("aus dem Seitenbild")
    assert ocr.pdf_thumbnail(pdf) is not None


@needs_poppler
def test_pdf_text_has_a_size_limit(monkeypatch):
    """Viele Seiten knapp unter der Speichergrenze ergeben hunderte MB Text: nicht in Speicher und Datenbank laden."""
    monkeypatch.setattr(ocr, "ocr_image", lambda data: "aus dem Seitenbild")
    pdf = text_bomb(60_000, 100)
    assert ocr.pdf_text(pdf).startswith("aus dem Seitenbild")


def test_external_programs_run_with_memory_limit(monkeypatch, tmp_path):
    started = []

    def fake(cmd, **_):
        started.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    pdf = text_pdf("Rechnung")
    ocr.pdf_text(pdf)
    ocr.pdf_thumbnail(pdf)
    ocr.render_pdf_page(pdf, 1)
    ocr._pdf_logo(tmp_path / "a.pdf", tmp_path, "")
    ocr._tesseract(tmp_path / "a.png", "3")
    export._image_pdf(receipt_image())
    programs = [next(c for c in cmd if c in ("pdftotext", "pdftoppm", "tesseract")) for cmd in started]
    assert programs == ["pdftotext", "pdftoppm", "pdftoppm", "pdftoppm", "pdftoppm", "tesseract", "tesseract"]
    assert all(cmd[0] == "prlimit" and cmd[1].startswith("--as=") for cmd in started)


@needs_poppler
def test_slow_preview_does_not_fail_document(admin, app, monkeypatch):
    run = subprocess.run

    def slow(cmd, **kw):
        if "pdftoppm" in cmd and "-singlefile" in cmd:
            raise subprocess.TimeoutExpired(cmd, 60)
        return run(cmd, **kw)

    monkeypatch.setattr(subprocess, "run", slow)
    pdf = text_pdf("Rechnung Nr. 5 Rechnungsbetrag 99,90 EUR vom 01.12.2026")
    r = admin.client.post("/api/docs", data={"visibility": "private"}, files=[("files", ("r.pdf", pdf, "application/pdf"))])
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{r.json()['id']}").json()
    assert d["ocr_status"] == "done" and d["meta"]["amount"] == "99.90"
    assert d["pages"][0]["has_thumb"] is False
    assert ocr.render_pdf_page(pdf, 1) is None


@needs_poppler
def test_one_document_cannot_block_text_recognition(monkeypatch):
    """Alle Belege warten auf denselben Auftrag: Viele langsame Seiten dürfen ihn nicht stundenlang aufhalten."""
    clock, read = [0.0], []

    def slow(data, quick=False):
        clock[0] += 400
        read.append(quick)
        return f"Seite {len(read)}"

    monkeypatch.setattr(ocr, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(ocr, "ocr_image", slow)
    writer = PdfWriter()
    for _ in range(8):
        writer.add_blank_page(100, 100)
    pdf = io.BytesIO()
    writer.write(pdf)
    text = ocr.recognize([("application/pdf", pdf.getvalue()), ("image/jpeg", b""), ("application/pdf", pdf.getvalue())])
    assert read == [False, False, True, True, True]  # ab 10 Minuten nur noch schnell, ab 30 gar nicht mehr
    assert "Seite 5" in text and text.endswith("\f\n\n\f\n")  # je Foto bleibt ein Abschnitt (Export)


def test_deleted_document_ends_text_recognition(admin, app, monkeypatch):
    read = []

    def delete_while_reading(data, quick=False):
        read.append(data)
        with app.state.ctx.db.transaction() as conn:
            conn.execute("DELETE FROM documents")
        return "SPAR"

    monkeypatch.setattr(ocr, "ocr_image", delete_while_reading)
    files = [("files", (f"{i}.jpg", jpeg_bytes(unique=True), "image/jpeg")) for i in range(3)]
    assert admin.client.post("/api/docs", data={"visibility": "private"}, files=files).status_code == 200
    app.state.ctx.ocr.wait(60)
    assert len(read) == 1
