from pathlib import Path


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
