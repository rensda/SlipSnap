"""Dokumentarten verwalten: anlegen, umbenennen, löschen."""


def _types(client):
    return {t["name"]: t for t in client.get("/api/doctypes").json()["types"]}


def test_doc_types_crud_and_rename_reaches_private_docs(family):
    admin, anna = family
    t = _types(admin.client)
    assert "Kassenbon" in t and t["Sonstiges"]["fixed"] is True and t["Rechnung"]["fixed"] is False
    assert admin.client.get("/api/docs/types").json()["types"][-1] == "Sonstiges"

    # Annas privater Beleg: der Server kann ihn ohne Anna nicht entschlüsseln
    doc = anna.upload("private", doc_type="Rechnung").json()
    assert doc["meta"]["doc_type"] == "Rechnung"

    # Umbenennen wirkt trotzdem auf ihn
    assert admin.client.patch(f"/api/doctypes/{t['Rechnung']['id']}", json={"name": "Faktura"}).status_code == 200
    assert anna.client.get(f"/api/docs/{doc['id']}").json()["meta"]["doc_type"] == "Faktura"
    ids = [d["id"] for d in anna.client.get("/api/docs", params={"doc_type": "Faktura"}).json()["documents"]]
    assert ids == [doc["id"]]
    assert "Faktura" in admin.client.get("/api/docs/types").json()["types"]

    # Neue Art anlegen und verwenden (Name, Groß-/Kleinschreibung egal)
    r = anna.client.post("/api/doctypes", json={"name": "Steuerbescheid"})
    assert r.status_code == 200, r.text
    assert anna.client.post("/api/doctypes", json={"name": "steuerbescheid"}).status_code == 409
    assert anna.client.patch(f"/api/doctypes/{r.json()['id']}", json={"name": "faktura"}).status_code == 409
    r2 = anna.client.patch(f"/api/docs/{doc['id']}", json={"doc_type": "steuerbescheid"})
    assert r2.status_code == 200 and r2.json()["meta"]["doc_type"] == "Steuerbescheid"
    assert anna.client.patch(f"/api/docs/{doc['id']}", json={"doc_type": "Gibtsnicht"}).status_code == 422
    assert anna.upload("private", doc_type="Gibtsnicht").status_code == 422

    # Löschen: Dokumente gelten als „Sonstiges“; „Sonstiges“ bleibt
    assert anna.client.delete(f"/api/doctypes/{r.json()['id']}").status_code == 200
    assert anna.client.get(f"/api/docs/{doc['id']}").json()["meta"]["doc_type"] == "Sonstiges"
    assert anna.client.delete(f"/api/doctypes/{t['Sonstiges']['id']}").status_code == 400
    assert anna.client.delete("/api/doctypes/9999").status_code == 404
    assert anna.client.post("/api/doctypes", json={"name": "  "}).status_code == 422
