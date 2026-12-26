"""Größengrenze für Anfragen: gilt vor der Anmeldung, Uploads zählen selbst."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time

import pytest

from app import server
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


@pytest.mark.parametrize("path,body", [
    ("/api/recover", b'{"x":[' + b"[]," * 80_000 + b"[]]}"),
    ("/api/invite/info", b"[" + b"[]," * 80_000 + b"[]]")])
def test_validation_errors_do_not_echo_the_request(app, path, body):
    r = new_client(app).post(path, content=body, headers=JSON)
    assert r.status_code == 422 and len(r.content) < 2000
    assert all(set(e) == {"type", "loc", "msg"} for e in r.json()["detail"])


def test_many_invalid_widgets_give_a_short_answer(admin):
    r = admin.client.put("/api/home/widgets", json={"widgets": [{}] * 50_000})
    assert r.status_code == 422 and len(r.content) < 5000


@pytest.mark.skipif(os.name != "posix", reason="Signale")
def test_endless_headers_are_cut_off(tmp_path):
    """Echter Server mit den Einstellungen aus app.server: ohne Grenze sammelt er Kopfzeilen im Arbeitsspeicher."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "SLIPSNAP_TLS": "off", "SLIPSNAP_PORT": str(port), "SLIPSNAP_DATA_DIR": str(tmp_path / "data"),
           "SLIPSNAP_MASTER_KEY_FILE": str(tmp_path / "keys" / "master.key"), "SLIPSNAP_UID": "0",
           "SLIPSNAP_RP_ID": "localhost", "SLIPSNAP_ORIGIN": "https://localhost"}
    root = os.path.dirname(os.path.dirname(server.__file__))
    p = subprocess.Popen([sys.executable, "-m", "app.server"], env=env, cwd=root,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            assert p.poll() is None
            try:
                conn = socket.create_connection(("127.0.0.1", port), timeout=10)
                break
            except OSError:
                time.sleep(0.1)
        with conn:
            conn.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n")
            with pytest.raises(OSError):  # der Server legt auf
                for _ in range(20):
                    conn.sendall(b"a:\r\n" * (1024 * 1024 // 4))
        with socket.create_connection(("127.0.0.1", port), timeout=10) as ok:
            ok.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            assert ok.recv(100).startswith(b"HTTP/1.1 200")
    finally:
        p.send_signal(signal.SIGTERM)
        p.wait(30)
