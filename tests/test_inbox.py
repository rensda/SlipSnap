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
