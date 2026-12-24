"""Sichern wartet nicht auf Lage-Erkennung und Zuschnitt: die macht der Hintergrundauftrag."""
import io
import threading

import pytest
from PIL import Image
from pypdf import PdfWriter

from app import ocr, storage
from conftest import jpeg_bytes, new_client
from test_orientation import needs_rapid, receipt


@pytest.fixture
def slow(monkeypatch):
    """Ersatz für die langsamen Schritte: dreht jedes Bild um 90° und zählt mit."""
    calls = []
    monkeypatch.setattr(ocr, "orientation", lambda img: calls.append(img.size) or 90)
    monkeypatch.setattr(ocr, "text_boxes", lambda img: None)
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: "\n\f\n".join("SPAR" for _ in pages))
    return calls


@pytest.fixture
def held(app, monkeypatch):
    """Aufträge zurückhalten (Server startet vor der Verarbeitung neu); held() lässt sie wieder zu."""
    jobs = []
    enqueue = app.state.ctx.ocr.enqueue
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: jobs.append((a, k)))

    def release(run=False):
        monkeypatch.setattr(app.state.ctx.ocr, "enqueue", enqueue)
        for a, k in jobs if run else []:
            enqueue(*a, **k)
    release.jobs = jobs
    return release


def _photo(size=(1200, 800)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (90, 90, 90)).save(buf, "JPEG", comment=jpeg_bytes(unique=True)[:60])
    return buf.getvalue()


def _save(person, *files, visibility="shared"):
    r = person.client.post("/api/docs", data={"visibility": visibility}, files=[("files", f) for f in files])
    assert r.status_code == 200, r.text
    assert "unfinished" not in r.json()["meta"]
    return r.json()["id"]


def _doc(person, doc_id):
    d = person.client.get(f"/api/docs/{doc_id}").json()
    assert "unfinished" not in d["meta"]
    return d


def _size(person, doc_id, page=1, thumb=False):
    r = person.client.get(f"/api/docs/{doc_id}/pages/{page}", params={"thumb": thumb})
    assert r.status_code == 200, r.text
    return Image.open(io.BytesIO(r.content)).size


@needs_rapid
@pytest.mark.parametrize("visibility", ["private", "shared"])
def test_photo_is_stored_at_once_and_finished_after_restart(admin, app, held, visibility):
    buf = io.BytesIO()
    receipt().rotate(90, expand=True).save(buf, "JPEG", quality=92)
    doc_id = _save(admin, ("bon.jpg", buf.getvalue(), "image/jpeg"), visibility=visibility)
    assert held.jobs and _size(admin, doc_id) == (1200, 800)
    held()
    listed = admin.client.get("/api/docs").json()["documents"][0]  # Liste stellt offene Aufträge wieder ein
    assert listed["ocr_status"] == "pending" and "unfinished" not in listed["meta"]
    app.state.ctx.ocr.wait(120)
    w, h = _size(admin, doc_id)
    assert h > w and _size(admin, doc_id, thumb=True)[1] == 480
    d = _doc(admin, doc_id)
    assert d["ocr_status"] == "done" and d["meta"]["amount"] == "3.02"
    assert d["pages"][0]["size"] == len(admin.client.get(f"/api/docs/{doc_id}/pages/1").content)


def test_only_photos_are_finished_and_order_stays(admin, app, slow, held):
    w = PdfWriter()
    w.add_blank_page(300, 300)
    pdf = io.BytesIO()
    w.write(pdf)
    files = [("a.jpg", _photo(), "image/jpeg"), ("b.pdf", pdf.getvalue(), "application/pdf"),
             ("c.jpg", _photo((1000, 600)), "image/jpeg")]
    doc_id = _save(admin, *files)
    assert not slow  # beim Sichern keine Lage-Erkennung
    # gleiche Datei nochmals: auch vor der Verarbeitung erkannt (Prüfsumme des Originals)
    r = admin.client.post("/api/docs", data={"visibility": "shared"}, files=[("files", files[0])])
    assert r.status_code == 409
    with app.state.ctx.db.transaction() as conn:
        conn.execute("UPDATE documents SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (doc_id,))
    before = _doc(admin, doc_id)
    held(run=True)
    app.state.ctx.ocr.wait(60)
    assert slow == [(1200, 800), (1000, 600)]
    # Bild-Adresse = Zeitstempel und Größe: neu nur für fertige Fotos, sonst lädt die App jedes Mal alle neu
    after = _doc(admin, doc_id)
    assert after["updated_at"] == before["updated_at"]
    assert [a["size"] != b["size"] for a, b in zip(after["pages"], before["pages"])] == [True, False, True]
    assert _size(admin, doc_id) == (800, 1200) and _size(admin, doc_id, 3) == (600, 1000)
    assert admin.client.get(f"/api/docs/{doc_id}/pages/2").content == pdf.getvalue()
    assert [p["mime"] for p in _doc(admin, doc_id)["pages"]] == ["image/jpeg", "application/pdf", "image/jpeg"]


def test_private_photo_is_finished_after_logout(admin, app, slow, held):
    """Der Auftrag hat den Belegschlüssel schon: Abmelden direkt nach dem Sichern stört nicht."""
    doc_id = _save(admin, ("a.jpg", _photo(), "image/jpeg"), visibility="private")
    assert admin.client.post("/api/logout").status_code == 200
    held(run=True)
    app.state.ctx.ocr.wait(60)
    assert slow and admin.login().status_code == 200
    assert _doc(admin, doc_id)["ocr_status"] == "done" and _size(admin, doc_id) == (800, 1200)


def test_crash_between_file_and_database(admin, app, slow, held, monkeypatch):
    """Absturz, nachdem Seite 1 ersetzt, aber noch nicht eingetragen ist: nichts verloren, nichts doppelt gedreht."""
    doc_id = _save(admin, ("a.jpg", _photo(), "image/jpeg"), ("b.jpg", _photo(), "image/jpeg"))
    files = app.state.ctx.files
    write_thumb = files.write_thumb

    def crash(*a, **k):
        raise SystemExit
    monkeypatch.setattr(files, "write_thumb", crash)
    with pytest.raises(SystemExit):
        app.state.ctx.ocr._process(*held.jobs[0][0])
    monkeypatch.setattr(files, "write_thumb", write_thumb)
    assert _size(admin, doc_id) == (800, 1200) and _size(admin, doc_id, 2) == (1200, 800)
    assert _doc(admin, doc_id)["ocr_status"] == "pending"

    held()
    admin.client.get("/api/docs")
    app.state.ctx.ocr.wait(60)
    d = _doc(admin, doc_id)
    assert d["ocr_status"] == "done" and len(slow) == 2  # jedes Foto genau einmal
    for p in (1, 2):
        assert _size(admin, doc_id, p) == (800, 1200) and _size(admin, doc_id, p, thumb=True) == (320, 480)
        assert d["pages"][p - 1]["size"] == len(admin.client.get(f"/api/docs/{doc_id}/pages/{p}").content)


def test_error_keeps_photo_and_can_be_repeated(admin, app, slow, held, monkeypatch):
    doc_id = _save(admin, ("a.jpg", _photo(), "image/jpeg"))
    before = admin.client.get(f"/api/docs/{doc_id}/pages/1").content
    finish = storage.finish_page
    monkeypatch.setattr(storage, "finish_page", lambda data: 1 / 0)
    held(run=True)
    app.state.ctx.ocr.wait(60)
    assert _doc(admin, doc_id)["ocr_status"] == "done"
    assert admin.client.get(f"/api/docs/{doc_id}/pages/1").content == before
    monkeypatch.setattr(storage, "finish_page", finish)
    for _ in range(2):  # „Text neu“ holt es nach; danach wird nur noch bei Bedarf nachgebessert
        assert admin.client.post(f"/api/docs/{doc_id}/ocr").status_code == 200
        app.state.ctx.ocr.wait(60)
        monkeypatch.setattr(ocr, "orientation", lambda img: 0)
        monkeypatch.setattr(storage, "finish_page", lambda data: 1 / 0)
        assert _size(admin, doc_id) == (800, 1200)


@pytest.mark.parametrize("when", ["waiting", "running"])
def test_made_private_before_photo_is_finished(admin, app, slow, monkeypatch, when):
    """Neuer Belegschlüssel, während der Auftrag mit dem alten noch wartet oder läuft: der neue macht weiter."""
    gate, worker, ai = threading.Event(), app.state.ctx.ocr, []
    monkeypatch.setattr(worker, "_ai", lambda doc_id, visibility, gen, contents: ai.append(visibility))
    worker._pool.submit(gate.wait, 60)
    doc_id = _save(admin, ("a.jpg", _photo(), "image/jpeg"))
    make_private = lambda: admin.client.patch(f"/api/docs/{doc_id}", json={"visibility": "private"})  # noqa: E731
    if when == "waiting":
        assert make_private().status_code == 200
    else:
        finish = storage.finish_page

        def rekey(data):
            monkeypatch.setattr(storage, "finish_page", finish)
            assert make_private().status_code == 200
            return finish(data)
        monkeypatch.setattr(storage, "finish_page", rekey)
    gate.set()
    worker.wait(60)
    worker.wait(60)
    d = _doc(admin, doc_id)
    assert (d["visibility"], d["ocr_status"]) == ("private", "done") and _size(admin, doc_id) == (800, 1200)
    assert ai == ["private"]  # nie mehr als „für alle“ an die KI-Erkennung


def test_very_long_screenshot_is_stored(admin, held):
    """JPEG kann höchstens 65.500 Punkte je Seite: längere Bilder verkleinern statt mit einem Fehler abzulehnen."""
    for height, stored in ((65_500, (20, 65_500)), (70_000, (19, 65_500))):
        buf = io.BytesIO()
        Image.new("P", (20, height), 7).save(buf, "PNG")
        assert _size(admin, _save(admin, ("lang.png", buf.getvalue(), "image/png"))) == stored


def test_shortcut_upload_is_quick_too(admin, app, slow, held):
    token = admin.client.post("/api/upload-token").json()["token"]
    r = new_client(app).post("/api/inbox?visibility=private", headers={"Authorization": f"Bearer {token}"},
                             files=[("files", ("a.jpg", _photo(), "image/jpeg"))])
    assert r.status_code == 200 and not slow
    held(run=True)
    app.state.ctx.ocr.wait(60)
    assert _size(admin, r.json()["id"]) == (800, 1200)


def test_export_before_processing_is_upright(admin, app, slow, held, monkeypatch):
    """Direkt nach dem Sichern geteilt: der Empfänger bekommt trotzdem das gedrehte, zugeschnittene Foto."""
    from app import export
    doc_id = _save(admin, ("a.jpg", _photo(), "image/jpeg"))
    seen = []
    monkeypatch.setattr(export, "_image_pdf", lambda data: seen.append(Image.open(io.BytesIO(data)).size))
    assert admin.client.get(f"/api/docs/{doc_id}/export.pdf").status_code == 200
    assert seen == [(800, 1200)]


@pytest.mark.parametrize("fmt, size", [("JPEG", 40), ("GIF", 40), ("GIF", 70_000)])
def test_comment_in_the_photo_is_not_kept(admin, fmt, size):
    """Der Kommentar einer Bilddatei kann z. B. einen Ort enthalten. Ein sehr langer führte zum Fehler 500."""
    buf = io.BytesIO()
    Image.new("RGB", (300, 400), (120, 90, 60)).save(buf, fmt, comment=b"GEHEIM" + b"x" * size)
    assert b"GEHEIM" in buf.getvalue()
    url = f"/api/docs/{_save(admin, (f'a.{fmt.lower()}', buf.getvalue(), f'image/{fmt.lower()}'))}"
    for thumb in (0, 1):
        assert b"GEHEIM" not in admin.client.get(f"{url}/pages/1", params={"thumb": thumb}).content
