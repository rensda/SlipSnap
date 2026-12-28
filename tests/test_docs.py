import io
import os
import zipfile
from pathlib import Path

import pytest


def test_private_document_only_visible_to_owner(family, settings):
    admin, anna = family
    r = admin.upload("private", title="Geheimer Vertrag", doc_type="Vertrag", doc_date="2026-12-01")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["meta"]["title"] == "Geheimer Vertrag"
    assert [d["id"] for d in admin.client.get("/api/docs").json()["documents"]] == [doc["id"]]
    assert anna.client.get("/api/docs").json()["documents"] == []
    assert anna.client.get(f"/api/docs/{doc['id']}").status_code == 404
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1").status_code == 404
    # Auch auf der Platte ist nichts im Klartext
    for f in Path(settings.files_dir).rglob("*.bin"):
        assert b"JFIF" not in f.read_bytes()


def test_shared_document_visible_to_all(family):
    admin, anna = family
    doc = admin.upload("shared", title="Stromrechnung").json()
    docs = anna.client.get("/api/docs").json()["documents"]
    assert [d["id"] for d in docs] == [doc["id"]]
    assert docs[0]["is_owner"] is False
    page = anna.client.get(f"/api/docs/{doc['id']}/pages/1")
    assert page.status_code == 200 and page.content[:2] == b"\xff\xd8"
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1?thumb=true").status_code == 200
    # Nur der Besitzer darf die Sichtbarkeit ändern
    assert anna.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "private"}).status_code == 403
    assert anna.client.delete(f"/api/docs/{doc['id']}").status_code == 403


def test_change_visibility(family):
    admin, anna = family
    doc = admin.upload("shared").json()
    r = admin.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "private", "title": "Neu"})
    assert r.status_code == 200 and r.json()["meta"]["title"] == "Neu"
    assert anna.client.get("/api/docs").json()["documents"] == []
    admin.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "shared"})
    assert len(anna.client.get("/api/docs").json()["documents"]) == 1


def test_private_doc_survives_relogin(admin):
    doc = admin.upload("private").json()
    admin.client.post("/api/logout")
    admin.login()
    assert admin.client.get(f"/api/docs/{doc['id']}/pages/1").status_code == 200


def test_admin_cannot_read_private_docs_of_others(family):
    admin, anna = family
    doc = anna.upload("private").json()
    assert admin.client.get(f"/api/docs/{doc['id']}").status_code == 404
    assert admin.client.get("/api/docs").json()["documents"] == []


def test_delete_user_keeps_shared_docs(family):
    admin, anna = family
    shared = anna.upload("shared").json()
    anna.upload("private")
    anna_id = shared["owner"]["id"]
    r = admin.client.delete(f"/api/users/{anna_id}")
    assert r.json()["deleted_private_documents"] == 1
    docs = admin.client.get("/api/docs").json()["documents"]
    assert [d["id"] for d in docs] == [shared["id"]] and docs[0]["is_owner"]


def test_pdf_upload_and_rejects_garbage(admin):
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buf, "PDF")
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("a.pdf", buf.getvalue(), "application/pdf"))])
    assert r.status_code == 200 and r.json()["pages"][0]["mime"] == "application/pdf"
    # kaputtes PDF lässt sich nicht auf Schadcode prüfen
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("a.pdf", b"%PDF-1.4\n%test\n", "application/pdf"))])
    assert r.status_code == 415 and "geprüft" in r.json()["detail"]
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("a.txt", b"hallo", "text/plain"))])
    assert r.status_code == 415


def test_multi_page_document(admin):
    from conftest import jpeg_bytes
    r = admin.client.post("/api/docs", data={"visibility": "shared"}, files=[
        ("files", ("1.jpg", jpeg_bytes(), "image/jpeg")), ("files", ("2.jpg", jpeg_bytes((0, 0, 255)), "image/jpeg"))])
    assert [p["page_no"] for p in r.json()["pages"]] == [1, 2]


def test_requires_login(app):
    from conftest import new_client
    assert new_client(app).get("/api/docs").status_code == 401


def test_pdf_page_render(admin):
    import io as _io

    from PIL import Image as _Img
    buf = _io.BytesIO()
    _Img.new("RGB", (600, 800), "white").save(buf, "PDF", save_all=True,
                                              append_images=[_Img.new("RGB", (600, 800), "gray")])
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("scan.pdf", buf.getvalue(), "application/pdf"))])
    assert r.status_code == 200, r.text
    doc_id = r.json()["id"]
    r = admin.client.get(f"/api/docs/{doc_id}/pages/1/render?p=2")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-page-count"] == "2" and r.content[:2] == b"\xff\xd8"
    assert admin.client.get(f"/api/docs/{doc_id}/pages/1/render?p=3").status_code == 404
    img = admin.upload("private").json()
    assert admin.client.get(f"/api/docs/{img['id']}/pages/1/render").status_code == 404


def _dir_of(settings, doc_id: str) -> Path:
    return Path(settings.files_dir) / doc_id[:2] / doc_id


def test_switch_to_private_rekeys_document(app, family, settings):
    """„Für alle“ → „nur für mich“: neuer Belegschlüssel, alles neu verschlüsselt.

    Der alte Schlüssel ist mit dem Familienschlüssel (aus dem Master-Schlüssel ableitbar)
    eingepackt; mit ihm darf danach nichts mehr lesbar sein."""
    import pytest

    from app import crypto
    from app.routes_docs import _aad
    admin, anna = family
    c = app.state.ctx
    doc = admin.upload("shared", title="Arztbrief").json()
    c.ocr.wait(120)
    with c.db.connect() as conn:
        old = conn.execute("SELECT * FROM documents WHERE id=?", (doc["id"],)).fetchone()
    old_dek = crypto.decrypt(c.family_key, old["wrapped_key"], _aad(doc["id"], "key"))
    with c.db.transaction() as conn:  # erkannter Text (ohne Tesseract in der Testumgebung selbst gesetzt)
        conn.execute("UPDATE documents SET ocr_text=? WHERE id=?",
                     (crypto.encrypt(old_dek, b"Befund vertraulich", _aad(doc["id"], "text")), doc["id"]))
    before = admin.client.get(f"/api/docs/{doc['id']}/pages/1").content

    r = admin.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "private"})
    assert r.status_code == 200 and r.json()["meta"]["title"] == "Arztbrief"

    with c.db.connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc["id"],)).fetchone()
    assert row["file_gen"] == 1
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old_dek, row["meta"], _aad(doc["id"], "meta"))
    assert row["ocr_text"] is not None
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old_dek, row["ocr_text"], _aad(doc["id"], "text"))
    files = list(_dir_of(settings, doc["id"]).glob("*.bin"))
    assert sorted(f.name for f in files) == ["1.g1.bin", "1.g1.thumb.bin"]  # alte Dateien sind gelöscht
    for f in files:
        for part in ("file", "thumb"):
            with pytest.raises(crypto.DecryptionError):
                crypto.decrypt(old_dek, f.read_bytes(), f"{doc['id']}/1/{part}")

    # Für den Besitzer bleibt alles lesbar, für andere nicht mehr sichtbar
    assert admin.client.get(f"/api/docs/{doc['id']}/pages/1").content == before
    assert admin.client.get(f"/api/docs/{doc['id']}/pages/1?thumb=true").status_code == 200
    d = admin.client.get(f"/api/docs/{doc['id']}").json()
    assert d["meta"]["title"] == "Arztbrief" and d["text"] == "Befund vertraulich"
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1").status_code == 404
    # Zurück auf „für alle“ und wieder privat: nächste Generation
    admin.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "shared"})
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1").content == before
    admin.client.patch(f"/api/docs/{doc['id']}", json={"visibility": "private"})
    assert sorted(f.name for f in _dir_of(settings, doc["id"]).glob("*.bin")) == ["1.g2.bin", "1.g2.thumb.bin"]
    assert admin.client.get(f"/api/docs/{doc['id']}/export.pdf").status_code == 200


def test_rekey_failure_keeps_document_readable(app, admin, settings, monkeypatch):
    """Scheitert das Umschlüsseln, bleibt das Dokument mit altem Schlüssel und alten Dateien erhalten."""
    from app import audit
    doc = admin.upload("shared").json()
    app.state.ctx.ocr.wait(120)

    def boom(*a, **kw):
        raise RuntimeError("Absturz beim Speichern")

    monkeypatch.setattr(audit, "log", boom)  # schlägt nach dem Schreiben der neuen Dateien fehl
    client = new_client_for(admin)
    r = client.patch(f"/api/docs/{doc['id']}", json={"visibility": "private"})
    assert r.status_code == 500
    monkeypatch.undo()
    assert sorted(f.name for f in _dir_of(settings, doc["id"]).glob("*.bin")) == ["1.bin", "1.thumb.bin"]
    d = admin.client.get(f"/api/docs/{doc['id']}").json()
    assert d["visibility"] == "shared"
    assert admin.client.get(f"/api/docs/{doc['id']}/pages/1").status_code == 200


def new_client_for(person):
    """Gleiche Sitzung, aber Serverfehler als Antwort statt Ausnahme."""
    from fastapi.testclient import TestClient
    client = TestClient(person.client.app, base_url=str(person.client.base_url), raise_server_exceptions=False,
                        headers=dict(person.client.headers))
    client.cookies = person.client.cookies
    return client


def test_trashed_shared_pages_only_for_owner_or_admin(family):
    admin, anna = family
    doc = admin.upload("shared").json()
    assert admin.client.delete(f"/api/docs/{doc['id']}").status_code == 200
    # Anna ist weder Besitzerin noch Admin: Seiten im Papierkorb bleiben verborgen
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1").status_code == 404
    assert anna.client.get(f"/api/docs/{doc['id']}/pages/1?thumb=true").status_code == 404
    assert admin.client.get(f"/api/docs/{doc['id']}/pages/1?thumb=true").status_code == 200
    # Annas eigenes „für alle“-Dokument im Papierkorb: sie selbst und der Admin sehen es
    own = anna.upload("shared").json()
    anna.client.delete(f"/api/docs/{own['id']}")
    assert anna.client.get(f"/api/docs/{own['id']}/pages/1").status_code == 200
    assert admin.client.get(f"/api/docs/{own['id']}/pages/1?thumb=true").status_code == 200
    assert [d["id"] for d in anna.client.get("/api/docs/trash").json()["docs"]] == [own["id"]]


def test_create_doc_form_limits(admin):
    from conftest import jpeg_bytes
    from app.routes_docs import MAX_PAGES
    files = [("files", (f"{i}.jpg", jpeg_bytes(), "image/jpeg")) for i in range(MAX_PAGES + 1)]
    r = admin.client.post("/api/docs", data={"visibility": "private"}, files=files)
    assert r.status_code == 400
    r = admin.client.post("/api/docs", data={"visibility": "private", "notes": "x" * 100_000},
                          files=[("files", ("a.jpg", jpeg_bytes(), "image/jpeg"))])
    assert r.status_code == 400
    r = admin.client.post("/api/docs", data={"visibility": "öffentlich"},
                          files=[("files", ("a.jpg", jpeg_bytes(), "image/jpeg"))])
    assert r.status_code == 422
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("a.jpg", b"x" * (5 * 1024 * 1024 + 1), "image/jpeg"))])
    assert r.status_code == 413
    r = admin.client.post("/api/docs", content=b"", headers={
        "Content-Type": "multipart/form-data; boundary=x", "Content-Length": str(10**12)})
    assert r.status_code == 413
    r = admin.upload("private", title="Klein", tags="a,b")
    assert r.status_code == 200 and r.json()["meta"]["tags"] == ["a", "b"]


def test_upload_processing_limited_and_off_event_loop():
    """Höchstens UPLOAD_SLOTS Uploads werden gleichzeitig verarbeitet, und zwar im Threadpool."""
    import asyncio
    import threading
    import time

    from app import routes_docs
    lock = threading.Lock()
    running = {"now": 0, "max": 0}
    loop_threads = set()

    def work():
        loop_threads.add(threading.current_thread() is threading.main_thread())
        with lock:
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
        time.sleep(0.05)
        with lock:
            running["now"] -= 1

    async def main():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.005)

        t = asyncio.create_task(ticker())
        await asyncio.gather(*(routes_docs._in_upload_slot(work) for _ in range(6)))
        t.cancel()
        return ticks

    ticks = asyncio.run(main())
    assert running["max"] == routes_docs.UPLOAD_SLOTS == 2
    assert loop_threads == {False}
    assert ticks > 10  # die Ereignisschleife lief während der Verarbeitung weiter


def test_amount_rejects_exponent_nan_and_huge_values(admin):
    doc = admin.upload("shared").json()
    for bad in ("9E+999999999", "NaN", "Infinity", "-inf", "1e9", "1000000000"):
        r = admin.client.patch(f"/api/docs/{doc['id']}", json={"amount": bad})
        assert r.status_code == 400, bad
    r = admin.client.patch(f"/api/docs/{doc['id']}", json={"amount": "12,345"})
    assert r.status_code == 200 and r.json()["meta"]["amount"] == "12.35"


def test_delete_user_disables_their_mail_accounts(app, family):
    admin, anna = family
    anna_id = anna.upload("shared").json()["owner"]["id"]
    mail = app.state.ctx.mail
    mail.save(owner_id=anna_id, host="imap.example.com", username="x", password="y", enabled=True)
    assert admin.client.delete(f"/api/users/{anna_id}").status_code == 200
    acc = mail.config()
    assert acc["owner_id"] is None and acc["enabled"] is False


def test_upload_total_limit_counts_chunked_body(admin, monkeypatch):
    """Ohne Content-Length (chunked) zählt der Server beim Lesen und bricht früh ab."""
    import starlette.formparsers as fp
    from app.routes_docs import MAX_PAGES
    written = {"n": 0}

    class Counting(fp.SpooledTemporaryFile):
        def write(self, b):
            written["n"] += len(b)
            return super().write(b)
    monkeypatch.setattr(fp, "SpooledTemporaryFile", Counting)
    cap = MAX_PAGES * 5 * 1024 * 1024 + 1024 * 1024
    chunk = b"\0" * (1024 * 1024)

    def body():
        yield (b"--XyZ\r\nContent-Disposition: form-data; name=\"visibility\"\r\n\r\nprivate\r\n"
               b"--XyZ\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.jpg\"\r\n"
               b"Content-Type: image/jpeg\r\n\r\n")
        for _ in range(cap // len(chunk) + 50):
            yield chunk
        yield b"\r\n--XyZ--\r\n"
    r = admin.client.post("/api/docs", content=body(), headers={"Content-Type": "multipart/form-data; boundary=XyZ"})
    assert r.status_code == 413
    assert written["n"] <= cap


def test_export_zip_needs_no_temp_file(admin, monkeypatch):
    """Die ZIP entsteht beim Herunterladen, Beleg für Beleg: Früher füllte ein großer Export /tmp, danach ging kein Upload mehr."""
    import tempfile
    from app import routes_docs

    for title in ("A", "B", "B"):
        assert admin.upload("private", title=title).status_code == 200
    admin.client.app.state.ctx.ocr.wait(120)

    def forbidden(*a, **k):
        raise AssertionError("temporäre Datei")
    for name in ("NamedTemporaryFile", "TemporaryFile", "mkstemp", "TemporaryDirectory"):
        monkeypatch.setattr(tempfile, name, forbidden)
    monkeypatch.setattr(routes_docs.export, "build_pdf", lambda contents, **k: b"%PDF-" + os.urandom(100_000))
    with admin.client.stream("GET", "/api/docs/export.zip", headers={"Range": "bytes=0-10"}) as r:
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        assert r.headers["content-disposition"] == 'attachment; filename="SlipSnap-alle.zip"'
        data = b"".join(r.iter_bytes())
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.testzip() is None
    assert len(z.namelist()) == 4 and "Übersicht.csv" in z.namelist()


def _user(person):
    """Der angemeldete Benutzer, wie ihn die Routen bekommen."""
    from app.deps import CurrentUser
    from app.sessions import COOKIE

    s = person.client.app.state.ctx.sessions.get(person.client.cookies[COOKIE])
    return CurrentUser(s.user_id, "", "", False, s.user_key, s)


def test_export_zip_sends_each_document_when_it_is_ready(admin, monkeypatch):
    from app import routes_docs

    for title in ("A", "B"):
        admin.upload("private", title=title)
    ctx = admin.client.app.state.ctx
    ctx.ocr.wait(120)
    built = []
    monkeypatch.setattr(routes_docs, "_doc_pdf", lambda *a: built.append(1) or b"%PDF-1.4")
    chunks = routes_docs._zip(ctx, _user(admin), admin.client.get("/api/docs").json()["documents"], "de")
    assert next(chunks) and len(built) == 1
    assert next(chunks) and len(built) == 2


def test_lists_decrypt_one_request_at_a_time(admin, monkeypatch):
    """Gleichzeitige Listen bremsen sich sonst gegenseitig auf ein Mehrfaches der Zeit."""
    import threading
    import time
    from app import routes_docs

    admin.upload("private")
    admin.client.app.state.ctx.ocr.wait(120)
    running, most = [], []
    serialize = routes_docs._serialize

    def slow(*a, **k):
        running.append(1)
        most.append(len(running))
        time.sleep(0.05)
        running.pop()
        return serialize(*a, **k)
    monkeypatch.setattr(routes_docs, "_serialize", slow)
    codes = []
    urls = ["/api/docs", "/api/docs/overview", "/api/docs/trends", "/api/home"] * 2
    threads = [threading.Thread(target=lambda u=u: codes.append(admin.client.get(u).status_code)) for u in urls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert codes == [200] * len(urls) and max(most) == 1


def store_raw(app, meta: dict, name: str = "bon.png") -> str:
    """Speichert ein „für alle“-Dokument mit genau diesen Angaben, wie es eine ältere Version hinterlassen hat."""
    from app.routes_docs import store_document

    ctx = app.state.ctx
    doc_id, _ = store_document(ctx, 1, "shared", ctx.family_key, [((b"\x89PNG", "image/png", None), name, name)], meta)
    ctx.ocr.wait(30)
    return doc_id


def assert_everything_loads(family, doc_id: str) -> dict:
    """Liste, Übersicht, Detail und Papierkorb antworten für alle; gibt die Angaben des Dokuments zurück."""
    admin, anna = family
    for person in family:
        for url in ("/api/docs", "/api/docs/overview", "/api/docs/trends", f"/api/docs/{doc_id}"):
            assert person.client.get(url).status_code == 200, url
    meta = anna.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert admin.client.delete(f"/api/docs/{doc_id}").status_code == 200
    assert [d["id"] for d in admin.client.get("/api/docs/trash").json()["docs"]] == [doc_id]
    assert admin.client.post(f"/api/docs/{doc_id}/restore").status_code == 200
    return meta


def test_infinite_quantity_does_not_break_the_list(app, family, monkeypatch):
    from app import ocr

    doc_id = store_raw(app, {"items": [{"name": "Milch", "qty": float("inf"), "price": "5.00"}]})
    assert assert_everything_loads(family, doc_id)["items"] == [{"name": "Milch", "qty": 1, "price": "5.00"}]
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: f"BILLA\nBrot 2,00\nMilch\n{'9' * 400} x 1,00 5,00\nSUMME 7,00")
    doc_id = store_raw(app, {}, "neu.png")
    meta = family[0].client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert meta["amount"] == "7.00" and meta["items"][0]["name"] == "Brot"
    assert family[1].client.get("/api/docs").status_code == 200


def test_lone_surrogates_do_not_break_the_list(app, family):
    import hashlib

    from app import audit
    from app.routes_docs import find_same_file

    admin, anna = family
    # aus einer älteren Version
    doc_id = store_raw(app, {"notes": "Rechnung \ud800", "tags": ["\ud800"], "extracted": {"merchant": "\udfff"}}, "r\ud800.png")
    meta = assert_everything_loads(family, doc_id)
    assert (meta["notes"], meta["tags"], meta["original_names"]) == ("Rechnung ?", ["?"], ["r?.png"])
    # der Titel erscheint auch im Protokoll und beim nochmaligen Hochladen derselben Datei
    ctx = app.state.ctx
    titled = store_raw(app, {"title": "Titel \ud800"}, hashlib.sha256(b"x").hexdigest())
    with ctx.db.transaction() as conn:
        audit.log(conn, None, "update", titled, "shared", 1)
    assert admin.client.get("/api/audit").json()["entries"][0]["doc"]["title"] == "Titel ?"
    assert find_same_file(ctx, [(b"x", "image/png", "x.png")])["title"] == "Titel ?"
    # neu über die API
    r = anna.client.patch(f"/api/docs/{doc_id}", content=b'{"tags": ["Strom \\ud800", "\\ud83d\\ude00"]}',
                          headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["meta"]["tags"] == ["Strom ?", "😀"]
    assert_everything_loads(family, doc_id)


@pytest.mark.parametrize("value", ["12345678901234.00", "NaN", "-Infinity"])
def test_stored_impossible_amount_counts_as_empty(app, family, value):
    """Ältere Versionen übernahmen Beträge ungeprüft, danach ließ sich das Dokument nicht mehr bearbeiten."""
    admin, anna = family
    amount = {"amount": value, "currency": "EUR"}
    doc_id = store_raw(app, {"title": "Beleg", **amount, "extracted": dict(amount)})
    listed = anna.client.get("/api/docs").json()
    assert listed["summary"]["total"] == "0.00"
    assert listed["documents"][0]["meta"]["amount"] is None
    assert anna.client.get(f"/api/docs/{doc_id}").json()["meta"]["extracted"]["amount"] is None  # auch kein Vorschlag
    r = anna.client.patch(f"/api/docs/{doc_id}", json={"notes": "geprüft"})
    assert r.status_code == 200, r.text
    assert (r.json()["meta"]["title"], r.json()["meta"]["amount"]) == ("Beleg", None)
    r = anna.client.patch(f"/api/docs/{doc_id}", json={"amount": "12,50"})
    assert r.json()["meta"]["amount"] == "12.50"
