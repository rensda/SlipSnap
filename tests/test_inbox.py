"""Teilen vom iPhone: Upload per persönlichem Upload-Schlüssel (Kurzbefehl)."""
from fastapi.testclient import TestClient

from conftest import ORIGIN, jpeg_bytes


def new_client(app):
    return TestClient(app, base_url=ORIGIN)  # ohne Origin-Header, wie der Kurzbefehl


def _send(client, token, visibility=None, field="files"):
    url = "/api/inbox" + (f"?visibility={visibility}" if visibility else "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    # Kurzbefehle schicken keinen Origin-Header
    return client.post(url, headers=headers, files=[(field, ("IMG_1.jpg", jpeg_bytes((1, 2, 3), unique=True), "image/jpeg"))])


def test_upload_token_flow(app, family):
    admin, anna = family
    assert anna.client.get("/api/upload-token").json()["exists"] is False
    r = anna.client.post("/api/upload-token")
    token = r.json()["token"]
    assert token.startswith("ss1_") and r.json()["url"].endswith("/api/inbox")
    assert anna.client.get("/api/upload-token").json()["exists"] is True

    phone = new_client(app)  # ohne Sitzung, wie der Kurzbefehl
    shared = _send(phone, token)
    assert shared.status_code == 200, shared.text
    private = _send(phone, token, "private", field="datei")
    assert private.status_code == 200, private.text

    a = anna.client.get(f"/api/docs/{shared.json()['id']}").json()
    assert a["visibility"] == "shared" and a["is_owner"] and a["meta"]["original_names"] == ["IMG_1.jpg"]
    p = anna.client.get(f"/api/docs/{private.json()['id']}").json()
    assert p["visibility"] == "private"
    assert admin.client.get(f"/api/docs/{private.json()['id']}").status_code == 404
    assert admin.client.get(f"/api/docs/{shared.json()['id']}").status_code == 200

    # Falsche, fremde oder alte Schlüssel
    assert _send(phone, None).status_code == 401
    assert _send(phone, token[:-2] + "xx").status_code == 401
    uid = token.split("_")[1]
    assert _send(phone, token.replace(f"ss1_{uid}_", "ss1_1_")).status_code == 401
    assert _send(phone, "Unsinn").status_code == 401
    new = anna.client.post("/api/upload-token").json()["token"]
    assert _send(phone, token).status_code == 401
    assert _send(phone, new).status_code == 200
    assert anna.client.delete("/api/upload-token").status_code == 200
    assert _send(phone, new).status_code == 401

    # Sitzungs-Cookie allein reicht nicht
    assert anna.client.post("/api/inbox", files=[("files", ("a.jpg", jpeg_bytes(), "image/jpeg"))]).status_code == 401


def test_inbox_rejects_bad_files(app, admin):
    token = admin.client.post("/api/upload-token").json()["token"]
    phone = new_client(app)
    r = phone.post("/api/inbox", headers={"Authorization": f"Bearer {token}"},
                   files=[("files", ("x.txt", b"hallo", "text/plain"))])
    assert r.status_code == 415
    r = phone.post("/api/inbox", headers={"Authorization": f"Bearer {token}"}, data={"x": "1"})
    assert r.status_code == 400


def test_share_fallback_redirects(admin):
    r = admin.client.post("/share", files=[("files", ("a.jpg", jpeg_bytes(), "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/erfassen"
    m = admin.client.get("/manifest.webmanifest").json()
    assert m["share_target"]["action"] == "/share"


def _token_works(app, token):
    return _send(new_client(app), token).status_code == 200


def test_upload_token_revoked_on_credential_changes(app, family):
    """Gestohlenes Handy: Passkey löschen bzw. Passphrase/Wiederherstellungsschlüssel ändern sperrt auch den Kurzbefehl."""
    admin, anna = family
    pks = lambda: admin.client.get("/api/passkeys").json()["passkeys"]  # noqa: E731
    assert admin._register(admin.client.post("/api/passkeys/begin")).status_code == 200
    changes = [
        lambda: admin.client.post("/api/passphrase", json={"passphrase": "neue-passphrase-123"}),
        lambda: admin.client.post("/api/recovery-code"),
        lambda: admin.client.delete(f"/api/passkeys/{pks()[-1]['id']}"),
        lambda: admin._register(admin.client.post("/api/passkeys/begin"), passphrase="ganz-neu-und-geheim-1"),
    ]
    for change in changes:
        token = admin.client.post("/api/upload-token").json()["token"]
        assert _token_works(app, token)
        assert change().status_code == 200
        assert not _token_works(app, token)
        assert admin.client.get("/api/upload-token").json()["exists"] is False
    # Admin entfernt Annas Passkey: auch ihr Upload-Schlüssel ist weg
    token = anna.client.post("/api/upload-token").json()["token"]
    assert anna._register(anna.client.post("/api/passkeys/begin")).status_code == 200
    anna_id = next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == "anna")
    pk = admin.client.get(f"/api/users/{anna_id}/passkeys").json()["passkeys"][0]
    assert admin.client.delete(f"/api/users/{anna_id}/passkeys/{pk['id']}").status_code == 200
    assert not _token_works(app, token)


def test_inbox_duplicate_reveals_nothing(app, admin):
    """Mit dem Upload-Schlüssel erfährt man nicht, welcher private Beleg die Datei schon enthält."""
    token = admin.client.post("/api/upload-token").json()["token"]
    img = jpeg_bytes((9, 8, 7), unique=True)
    assert admin.client.post("/api/docs", data={"visibility": "private", "title": "Arztbefund"},
                             files=[("files", ("a.jpg", img, "image/jpeg"))]).status_code == 200
    r = new_client(app).post("/api/inbox?visibility=private", headers={"Authorization": f"Bearer {token}"},
                             files=[("files", ("x.jpg", img, "image/jpeg"))])
    assert r.status_code == 409
    assert r.json()["detail"] == {"message": "Diese Datei ist schon gespeichert"}


def test_inbox_leaves_out_known_files(app, admin):
    """Mehrere Dateien geteilt, eine davon schon gespeichert: Die übrigen kommen an, über den vorhandenen Beleg steht
    nichts in der Antwort."""
    token = admin.client.post("/api/upload-token").json()["token"]
    old, new = jpeg_bytes((9, 8, 7), unique=True), jpeg_bytes((7, 8, 9), unique=True)
    known = admin.client.post("/api/docs", data={"visibility": "private", "title": "Arztbefund"},
                              files=[("files", ("a.jpg", old, "image/jpeg"))]).json()["id"]
    send = lambda: new_client(app).post("/api/inbox", headers={"Authorization": f"Bearer {token}"}, files=[  # noqa: E731
        ("files", ("x.jpg", old, "image/jpeg")), ("files", ("y.jpg", new, "image/jpeg"))])
    r = send()
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "id": r.json()["id"], "message": "In SlipSnap gesichert",
                        "left_out": "Gesichert ohne „x.jpg“: Die Datei ist schon gespeichert"}
    doc = admin.client.get(f"/api/docs/{r.json()['id']}").json()
    assert doc["id"] != known and doc["origin"] == "share"
    assert doc["meta"]["original_names"] == ["y.jpg"] and doc["meta"]["notes"] == ""  # der andere Beleg ist privat
    r = send()
    assert r.status_code == 409 and r.json()["detail"] == {"message": "Diese Datei ist schon gespeichert"}
