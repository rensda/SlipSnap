"""Größengrenze für Anfragen: gilt vor der Anmeldung, Uploads zählen selbst."""
from __future__ import annotations

import pytest

from app.limits import BODY, OWN_BODY
from conftest import jpeg_bytes, new_client

JSON = {"Content-Type": "application/json"}


def flood(mb: int = 3):
    """Zu großer JSON-Körper ohne Content-Length."""
    yield b'{"username":"x","recovery_code":['
    for _ in range(mb):
        yield b"[]," * (1024 * 1024 // 3)
    yield b"[]]}"


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/recover"), ("POST", "/api/invite/info"), ("POST", "/api/login/finish"),
    ("POST", "/api/mail-import/accounts"), ("PATCH", "/api/docs/x"), ("POST", "/api/docs/category"),
    ("POST", "/api/backup/passphrase")])
def test_json_body_is_limited_before_login(app, method, path):
    r = new_client(app).request(method, path, content=flood(), headers=JSON)
    assert r.status_code == 413
    r = new_client(app).request(method, path, content=b" " * (BODY + 1), headers=JSON)  # mit Content-Length
    assert r.status_code == 413


def test_only_uploads_count_themselves(app):
    """Jede andere Route erbt die Grenze der App."""
    def walk(routes):
        for r in routes:
            yield r
            yield from walk(getattr(getattr(r, "original_router", None), "routes", []))

    own = {r.path for r in walk(app.routes) if getattr(r, "max_body_size", None) == OWN_BODY}
    assert {p.removeprefix("/api/docs") for p in own if p.startswith("/api/docs")} == {"", "/{doc_id}/rksv"}
    assert {p for p in own if not p.startswith("/api/docs")} == {"/api/inbox", "/api/backup/restore", "/share"}
    assert app.max_body_size == BODY


def test_upload_above_the_json_limit_still_works(admin):
    big = jpeg_bytes(unique=True) + b"\0" * (2 * BODY)
    r = admin.client.post("/api/docs", data={"visibility": "private"}, files=[("files", ("bon.jpg", big, "image/jpeg"))])
    assert r.status_code == 200, r.text


def test_shared_file_without_service_worker_opens_the_capture_view(app):
    r = new_client(app).post("/share", files=[("files", ("bon.jpg", b"x" * (2 * BODY), "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/erfassen"
