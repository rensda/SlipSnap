"""Kleine, präparierte Dateien und nie beendete Anfragen dürfen den Server nicht auslasten (Funde vom 28.12.2026)."""
import asyncio
import io
import struct
import threading
import time
import zipfile
import zlib

import pytest
from fastapi import HTTPException
from PIL import Image

from app import ocr, ocr_worker, pdfsafe, rksv, routes_docs, storage
from app.storage import UnsupportedFile
from conftest import jpeg_bytes


def _tiff(side: int, tile: int) -> bytes:
    """TIFF mit side×side Punkten in einer einzigen Kachel von tile×tile."""
    body = zlib.compress(bytes(min(tile, 1000) ** 2 * 3))
    tags = [(256, side), (257, side), (258, 8), (259, 8), (262, 2), (277, 3), (284, 1), (322, tile), (323, tile), (324, 0), (325, len(body))]
    data = 8 + 2 + 12 * len(tags) + 4
    entries = b"".join(struct.pack("<HHLL", t, 4 if t in (324, 325) else 3, 1, data if t == 324 else v) for t, v in tags)
    return b"II*\0" + struct.pack("<LH", 8, len(tags)) + entries + bytes(4) + body


def test_tiff_with_huge_tiles_is_refused():
    assert storage.open_image(_tiff(60, 64)).size == (60, 60)
    with pytest.raises(UnsupportedFile, match="zu groß"):
        storage.open_image(_tiff(100, 26736))


def _strips(n: int, side: int = 4000) -> bytes:
    """Unkomprimiertes TIFF in Schwarzweiß, dessen n Streifen alle auf dieselbe Stelle zeigen."""
    rows = side // 2
    size = side // 8 * rows
    at = 8 + 2 + 12 * 9 + 4
    tags = [(256, 1, side), (257, 1, side), (258, 1, 1), (259, 1, 1), (262, 1, 1), (273, n, at), (277, 1, 1), (278, 1, rows),
            (279, n, at + 4 * n)]
    return (b"II*\0" + struct.pack("<LH", 8, 9) + b"".join(struct.pack("<HHLL", t, 4, k, v) for t, k, v in tags) + bytes(4)
            + struct.pack("<L", at + 8 * n) * n + struct.pack("<L", size) * n + b"\xff" * size)


@pytest.mark.parametrize("n", [1000, 1_500_000])
def test_tiff_strips_are_not_read_again_and_again(n):
    """Vorher: 1000 Streifen 4 s, 25 MB davon Stunden. Auch ein fremder Absender kann so etwas an das Import-Postfach schicken."""
    assert storage.open_image(_strips(2)).size == (4000, 4000)
    data = _strips(n)
    start = time.perf_counter()
    with pytest.raises(UnsupportedFile):
        storage.open_image(data)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB", "RGBA", "CMYK", "I;16"])
@pytest.mark.parametrize("options", [{}, {"compression": "tiff_lzw"}, {"tiffinfo": {278: 1}}, {"big_tiff": True}])
def test_normal_tiffs_are_accepted(mode, options):
    buf = io.BytesIO()
    Image.new(mode, (300, 2000)).save(buf, "TIFF", **options)
    assert storage.open_image(buf.getvalue()).size == (300, 2000)


def test_drawing_pages_for_the_ai_has_a_time_limit(monkeypatch):
    drawn = []
    monkeypatch.setattr(ocr_worker, "AI_IMAGES_TIME", 0.1)
    monkeypatch.setattr(ocr, "pdf_page_count", lambda data: 4)
    monkeypatch.setattr(ocr, "render_pdf_page", lambda *a: drawn.append(1) or time.sleep(0.2))  # kein Bild: Zeitgrenze
    assert ocr_worker.OcrWorker._ai_images([("application/pdf", b"")] * 30) == [] and len(drawn) == 1


def _png(exif: bytes) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 30), "red").save(buf, "PNG", exif=exif)
    return buf.getvalue()


def test_huge_exif_is_not_evaluated():
    def exif(n):
        """Ausrichtung „um 90° drehen“ und n Brüche"""
        return (b"Exif\0\0II*\0" + struct.pack("<LH", 8, 2) + struct.pack("<HHLL", 0x112, 3, 1, 6)
                + struct.pack("<HHLL", 0x9999, 5, n, 38) + bytes(4) + struct.pack("<2L", 3, 7) * n)
    assert storage.open_image(_png(exif(3))).size == (30, 60)
    big = _png(exif(1_000_000))  # 8 MB
    start = time.perf_counter()
    assert storage.open_image(big).size == (60, 30)
    assert time.perf_counter() - start < 1


def test_jpeg_made_of_fill_bytes_is_refused():
    jpg = jpeg_bytes()
    assert storage.open_image(jpg[:2] + b"\xff" * 100 + jpg[2:]).size == (800, 1200)
    start = time.perf_counter()
    with pytest.raises(UnsupportedFile):
        storage.open_image(jpg[:2] + b"\xff" * 10_000_000 + jpg[2:])
    assert time.perf_counter() - start < 1


def test_images_of_one_upload_share_a_time_limit(monkeypatch):
    monkeypatch.setattr(routes_docs, "IMAGE_TIME", 0.1)
    done = []
    monkeypatch.setattr(routes_docs, "quick_store", lambda data: done.append(1) or time.sleep(0.2))
    with pytest.raises(HTTPException) as e:
        routes_docs.prepare_pages([(b"x", "image/jpeg", "a.jpg")] * 5, quick=True)
    assert e.value.status_code == 415 and len(done) == 1


def test_text_is_limited_and_lists_do_not_load_it(app, admin, monkeypatch):
    monkeypatch.setattr(ocr_worker, "MAX_TEXT", 1000)
    monkeypatch.setattr(ocr, "recognize", lambda *a, **k: "Versicherung " + "x" * 5000)
    doc = admin.upload("private", title="A").json()["id"]
    app.state.ctx.ocr.wait(120)
    assert len(admin.client.get(f"/api/docs/{doc}").json()["text"]) == 1000
    seen, real = [], routes_docs._serialize
    monkeypatch.setattr(routes_docs, "_serialize", lambda conn, row, *a, **k: seen.append("ocr_text" in row.keys()) or real(conn, row, *a, **k))
    for url in ("/api/docs", "/api/docs/overview", "/api/docs/trends", "/api/home"):
        assert admin.client.get(url).status_code == 200
    assert seen == [False] * 4
    assert [d["id"] for d in admin.client.get("/api/docs", params={"q": "versicherung"}).json()["documents"]] == [doc]
    assert admin.client.get("/api/docs", params={"q": "haftpflicht"}).json()["documents"] == []


@pytest.mark.parametrize("what", ["beschädigt", "gelöscht", "nur für mich", "umgeschlüsselt"])
def test_zip_stays_complete_when_a_document_changes_meanwhile(app, family, monkeypatch, what):
    admin, anna = family
    ids = {t: anna.upload("shared", title=t).json()["id"] for t in ("A", "B", "C")}
    app.state.ctx.ocr.wait(120)
    files, real = app.state.ctx.files, routes_docs._doc_pdf
    reader = anna if what == "umgeschlüsselt" else admin

    def change():
        if what == "beschädigt":
            next(files._dir(ids["B"]).glob("1.bin")).write_bytes(b"kaputt")
        elif what == "gelöscht":
            for path in ("", "/purge"):
                r = anna.client.delete(f"/api/docs/{ids['B']}{path}")
                assert r.status_code == 200, r.text
        else:
            assert anna.client.patch(f"/api/docs/{ids['B']}", json={"visibility": "private"}).status_code == 200

    def pdf(c, conn, row, dek, doc):
        if row["id"] == ids["B"] and not changed:
            changed.append(1)
            change()  # der Beleg ist schon geladen, die Datei noch nicht
        return real(c, conn, row, dek, doc)
    changed: list = []
    monkeypatch.setattr(routes_docs, "_doc_pdf", pdf)
    r = reader.client.get("/api/docs/export.zip")
    assert r.status_code == 200 and changed
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    titles = [n.rsplit(" ", 1)[1] for n in z.namelist() if n.endswith(".pdf")]
    assert sorted(titles) == (["A.pdf", "B.pdf", "C.pdf"] if what == "umgeschlüsselt" else ["A.pdf", "C.pdf"])
    overview = z.read("Übersicht.csv").decode()
    assert ("NICHT EXPORTIERT" in overview) == (what == "beschädigt")
    assert (";B;" in overview) == (what in ("beschädigt", "umgeschlüsselt"))


def test_unfinished_uploads_leave_room_for_others(app):
    c = app.state.ctx
    Room = routes_docs._Room
    with Room(c, "dieb") as a, Room(c, "dieb") as b, Room(c, "rene") as r:
        a.add(a.cap - 10)
        with pytest.raises(HTTPException) as e:
            b.add(11)
        assert e.value.status_code == 503
        b.add(10)
        r.add(r.cap)  # ein größtmöglicher Upload geht trotzdem noch
        with Room(c, "anna") as x, pytest.raises(HTTPException):
            x.add(1)  # mehr passt nicht nach /tmp
    assert Room.used == {}


def test_upload_that_stops_sending_is_cancelled(app, admin, monkeypatch):
    monkeypatch.setattr(routes_docs, "UPLOAD_IDLE", 0.3)

    async def run(endless: bool):
        async def stream():
            yield b"x"
            while endless:
                await asyncio.sleep(0.05)
                yield b"x"
            await asyncio.sleep(30)
        with routes_docs._Room(app.state.ctx, "a") as room:
            async for _ in routes_docs._limited_body(stream(), 1000, None, room):
                pass
    for endless in (False, True):
        monkeypatch.setattr(routes_docs, "UPLOAD_TIME", 1)
        start = time.monotonic()
        with pytest.raises(HTTPException) as e:
            asyncio.run(run(endless))
        assert e.value.status_code == 408 and time.monotonic() - start < 5
    assert routes_docs._Room.used == {}
    assert admin.upload("private").status_code == 200 and routes_docs._Room.used == {}


def _pdf(pages: int = 1) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (300, 400), "white")
    img.save(buf, "PDF", save_all=True, append_images=[img] * (pages - 1))
    return buf.getvalue()


def test_few_pdf_pages_are_drawn_at_the_same_time(app, family, monkeypatch):
    admin, anna = family
    doc = admin.client.post("/api/docs", data={"visibility": "shared"},
                            files=[("files", ("a.pdf", _pdf(), "application/pdf"))]).json()["id"]
    app.state.ctx.ocr.wait(120)
    running, most, lock = [], [], threading.Lock()

    def draw(*a, **k):
        with lock:
            running.append(1)
            most.append(len(running))
        time.sleep(0.1)
        with lock:
            running.pop()
        return jpeg_bytes()
    monkeypatch.setattr(ocr, "render_pdf_page", draw)
    monkeypatch.setattr(ocr, "pdf_page_count", lambda data: 1)

    def load(people) -> int:
        most.clear()
        codes = []
        threads = [threading.Thread(target=lambda p=p: codes.append(p.client.get(f"/api/docs/{doc}/pages/1/render").status_code))
                   for p in people for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert codes == [200] * len(threads)
        return max(most)
    assert load([admin]) == 2
    assert load([admin, anna]) == 3


def test_thumbnails_and_codes_do_not_block_the_queue(app, admin, monkeypatch):
    """Alle anderen Belege warten auf denselben Thread."""
    monkeypatch.setattr(ocr_worker, "THUMB_TIME", 0.2)
    monkeypatch.setattr(rksv, "SCAN_TIME", 0.2)
    thumbs, codes = [], []
    monkeypatch.setattr(ocr, "pdf_thumbnail", lambda data: thumbs.append(1) or time.sleep(0.3))
    monkeypatch.setattr(ocr, "render_pdf_page", lambda *a, **k: codes.append(1) or time.sleep(0.3))
    monkeypatch.setattr(ocr, "recognize", lambda *a, **k: "Text")
    files = [("files", (f"{n}.pdf", _pdf(n), "application/pdf")) for n in (1, 2, 3)]
    doc = admin.client.post("/api/docs", data={"visibility": "private"}, files=files).json()["id"]
    app.state.ctx.ocr.wait(60)
    assert len(thumbs) == len(codes) == 1
    assert admin.client.get(f"/api/docs/{doc}").json()["ocr_status"] == "done"


def test_automatic_action_behind_an_unclear_object_is_found():
    """Der Betrachter nimmt die zweite Fassung der Seite, pypdf wegen der Zeilenumbrüche im Objektkopf die erste."""
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /X (stream) %s >>\nendobj\n"
    pdf = (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
           b"2 0 obj\n<< /Type /Pages /Count 1 /Kids [4 0 R] >>\nendobj\n4 0 obj\n" + page % b""
           + b"8 0 obj\n)\nendobj\n4\n0\nobj\n%s"
           b"trailer\n<< /Size 9 /Root 1 0 R >>\nstartxref\n0\n%%%%EOF\n")
    assert pdfsafe.sanitize(pdf.replace(b"%%%%", b"%%").replace(b"%s", page % b""))[1] == []
    for action in (b"/AA << /O << /S /URI /URI (http://boese.example) >> >>", b"/#41A %x\n << /O 9 0 R >>", b"/AA 9 0 R"):
        assert "Automatische Aktion" in pdfsafe.sanitize(pdf.replace(b"%%%%", b"%%").replace(b"%s", page % action))[1], action


@pytest.mark.parametrize("wrap", [lambda s: s.replace(b" ", b"\xff"), lambda s: s.replace(b" ", b"\x80"), lambda s: b"(" + s + b" /Z 0)"],
                         ids=["0xFF", "0x80", "Zeichenkette"])
def test_active_content_only_chrome_can_read_is_found(wrap):
    """Chrome trennt auch bei 0x80 und 0xFF und liest eine Zeichenkette an der Stelle eines Schlüssels als weitere
    Schlüssel. pypdf und die Rohtextprüfung hielten solche PDFs für harmlos."""
    objects = [b"/Type /Catalog /Pages 2 0 R /Names << %s >>" % wrap(b"/JavaScript 4 0 R"), b"/Type /Pages /Count 1 /Kids [3 0 R]",
               b"/Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /V (Zeile \xff\x80 mit /JS)", b"/Names [(a) 5 0 R]",
               wrap(b"/S /JavaScript /JS (var a = 1;)")]
    pdf, at = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        at.append(len(pdf))
        pdf += b"%d 0 obj\n<< %s >>\nendobj\n" % (n, body)
    pdf += b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        b"".join(b"%010d 00000 n \n" % a for a in at), len(pdf))
    clean, found = pdfsafe.sanitize(pdf)
    assert "JavaScript" in found and pdfsafe.sanitize(clean) == (clean, [])


def test_text_in_values_is_not_active_content():
    pdf = _pdf(1).replace(b"/Type /Page\n", b"/Type /Page /V (/JS \xff/JavaScript) /DA (/AA 0 Tf)\n", 1)
    assert b"/DA (/AA" in pdf
    assert pdfsafe.sanitize(pdf) == (pdf, [])


def test_finishing_photos_does_not_block_the_queue(app, admin, monkeypatch):
    monkeypatch.setattr(ocr_worker, "FINISH_TIME", 0.2)
    done = []
    monkeypatch.setattr(storage, "finish_page", lambda data: done.append(1) or time.sleep(0.3) or (data, b"thumb"))
    monkeypatch.setattr(ocr, "recognize", lambda *a, **k: "Text")
    files = [("files", (f"{n}.jpg", jpeg_bytes(unique=True), "image/jpeg")) for n in range(3)]
    doc = admin.client.post("/api/docs", data={"visibility": "private"}, files=files).json()["id"]
    app.state.ctx.ocr.wait(60)
    assert len(done) == 1
    assert admin.client.get(f"/api/docs/{doc}").json()["ocr_status"] == "done"
    assert admin.client.get(f"/api/docs/{doc}/pages/3").status_code == 200
