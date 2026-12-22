"""Herkunft eines Dokuments (Symbol in der Liste): Kamera, Bild, PDF, Teilen, E-Mail."""
import io

from PIL import Image

from conftest import jpeg_bytes


def _pdf() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buf, "PDF")
    return buf.getvalue()


def _post(admin, origin=None, name="bon.jpg", data=None, mime="image/jpeg"):
    form = {"visibility": "private"} | ({"origin": origin} if origin is not None else {})
    r = admin.client.post("/api/docs", data=form, files=[("files", (name, data or jpeg_bytes(unique=True), mime))])
    assert r.status_code == 200, r.text
    return r.json()


def test_origin_from_app(admin):
    assert _post(admin, "camera")["origin"] == "camera"
    assert _post(admin, "photo")["origin"] == "photo"
    assert _post(admin, "share")["origin"] == "share"
    # ohne oder mit ungültiger Angabe: aus dem Dateityp; „mail“ darf die App nicht behaupten
    assert _post(admin)["origin"] == "photo"
    assert _post(admin, "mail")["origin"] == "photo"
    assert _post(admin, "", name="a.pdf", data=_pdf(), mime="application/pdf")["origin"] == "pdf"
    origins = {d["origin"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert origins == {"camera", "photo", "share", "pdf"}


def test_origin_when_the_first_file_is_left_out(admin):
    """PDF und Foto zusammen gewählt, das PDF gibt es schon: Der neue Beleg ist ein Bild."""
    pdf = ("files", ("a.pdf", _pdf(), "application/pdf"))
    assert admin.client.post("/api/docs", data={"visibility": "shared"}, files=[pdf]).json()["origin"] == "pdf"
    r = admin.client.post("/api/docs", data={"visibility": "shared", "origin": "pdf"},
                          files=[pdf, ("files", ("b.jpg", jpeg_bytes(unique=True), "image/jpeg"))])
    assert r.json()["left_out"] and r.json()["origin"] == "photo"


def test_origin_inbox(app, admin):
    from fastapi.testclient import TestClient
    from conftest import ORIGIN
    token = admin.client.post("/api/upload-token").json()["token"]
    r = TestClient(app, base_url=ORIGIN).post("/api/inbox", headers={"Authorization": f"Bearer {token}"},
                                              files=[("files", ("a.jpg", jpeg_bytes(unique=True), "image/jpeg"))])
    assert admin.client.get(f"/api/docs/{r.json()['id']}").json()["origin"] == "share"


def test_origin_for_older_documents(app, admin):
    """Bestand ohne gespeicherte Herkunft: Protokoll (Migration), sonst Notiz bzw. Dateityp, Bilder als Kamera."""
    img = _post(admin, "camera")
    pdf = _post(admin, name="a.pdf", data=_pdf(), mime="application/pdf")
    mail = _post(admin, "photo")
    admin.client.patch(f"/api/docs/{mail['id']}", json={"notes": "Per E-Mail von shop@example.com: Rechnung"})
    db = app.state.ctx.db
    with db.transaction() as conn:
        conn.execute("UPDATE documents SET origin=NULL")
    got = {d["id"]: d["origin"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert got == {img["id"]: "camera", pdf["id"]: "pdf", mail["id"]: "mail"}

    # Migration übernimmt E-Mail und Teilen aus dem Protokoll
    from app.db import _migrations
    sql = dict(_migrations())[10]
    backfill = sql[sql.index("UPDATE"):]
    with db.transaction() as conn:
        conn.execute("UPDATE audit_log SET detail='{\"source\": \"share\", \"pages\": 1}' "
                     "WHERE action='create' AND doc_id=?", (img["id"],))
        for stmt in backfill.split(";"):
            if stmt.strip() and not stmt.strip().startswith("--"):
                conn.execute(stmt)
    assert admin.client.get(f"/api/docs/{img['id']}").json()["origin"] == "share"


def test_origin_can_be_corrected(admin):
    doc = _post(admin, "camera")
    r = admin.client.patch(f"/api/docs/{doc['id']}", json={"origin": "share"})
    assert r.status_code == 200 and r.json()["origin"] == "share"
    # andere Änderungen lassen die Herkunft stehen
    assert admin.client.patch(f"/api/docs/{doc['id']}", json={"title": "X"}).json()["origin"] == "share"
    assert admin.client.patch(f"/api/docs/{doc['id']}", json={"origin": "irgendwas"}).status_code == 422
