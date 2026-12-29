"""Wer gesperrt wird, während seine Anfrage noch läuft, bewirkt danach nichts mehr. Und ein einzelnes Gerät belegt nie
alle Threads des Servers."""
import io
import socket
import threading
import time
import zipfile

import anyio.to_thread
import httpx
import pytest
from fastapi import HTTPException

from app import backup, routes_docs, routes_virus, virusscan
from app.sessions import COOKIE, MAX_PARALLEL
from conftest import ORIGIN, jpeg_bytes, new_client
from test_backup import FakeDrive

AI = {"enabled": True, "include_private": True, "providers": [
    {"id": "custom", "enabled": True, "base_url": "http://192.0.2.1", "models": ["m"]}]}
MAIL = {"name": "x", "host": "mail.example.test", "username": "u"}


@pytest.fixture
def two_admins(family):
    admin, anna = family
    assert admin.client.patch("/api/users/2", json={"is_admin": True}).status_code == 200
    return admin, anna


def _revoke(admin, how: str) -> None:
    r = {"kein Admin": lambda: admin.client.patch("/api/users/2", json={"is_admin": False}),
         "gesperrt": lambda: admin.client.patch("/api/users/2", json={"disabled": True}),
         "gelöscht": lambda: admin.client.delete("/api/users/2")}[how]()
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["kein Admin", "gesperrt", "gelöscht"])
def test_virus_server_cannot_delay_saving_until_after_the_lockout(two_admins, monkeypatch, how):
    admin, anna = two_admins

    def slow_ping(host, port):
        _revoke(admin, how)
        return "ClamAV"
    monkeypatch.setattr(routes_virus.virusscan, "ping", slow_ping)
    r = anna.client.post("/api/virus-scan", json={"enabled": True, "host": "192.0.2.1"})
    assert r.status_code in (401, 403)
    now = admin.client.get("/api/virus-scan").json()
    assert not now["enabled"] and now["host"] == ""


@pytest.mark.parametrize("method, path, body", [
    ("PUT", "/api/ai-settings", AI),
    ("POST", "/api/mail-import/accounts", MAIL),
    ("PUT", "/api/mail-import/accounts/1", MAIL | {"host": "andere.example.test"}),
    ("DELETE", "/api/mail-import/accounts/1", None),
    ("POST", "/api/backup/passphrase", {"passphrase": "eine ganz andere Passphrase"}),
    ("POST", "/api/backup/targets/server/schedule", {"enabled": False, "hour": 5, "keep": 1}),
    ("POST", "/api/backup/targets/gdrive/config", {"client_id": "fremde-id"}),
    ("POST", "/api/backup/targets/sftp/settings", {"host": "192.0.2.1", "port": 22, "username": "u", "password": "p", "path": "/x"}),
    ("POST", "/api/backup/targets/sftp/disconnect", None),
])
def test_settings_are_not_saved_after_the_lockout(app, two_admins, method, path, body):
    """Die Anfrage war schon berechtigt und wartet auf die Datenbank, dann wird der Benutzer gesperrt."""
    admin, anna = two_admins
    c = app.state.ctx
    assert admin.client.post("/api/mail-import/accounts", json=MAIL).status_code == 200

    def stored():
        with c.db.connect() as conn:
            return [tuple(r) for r in conn.execute("SELECT key, value FROM settings ORDER BY key")]
    before, real, done = stored(), c.settings_store._writing, []

    def late():
        if not done:
            done.append(True)
            _revoke(admin, "gesperrt")
        return real()
    c.settings_store._writing = late
    r = anna.client.request(method, path, json=body)
    assert done and r.status_code == 401, r.text
    assert stored() == before
    # für andere Threads und spätere Anfragen gilt die Prüfung nicht
    assert admin.client.request(method, path, json=body).status_code == 200


@pytest.mark.parametrize("how", ["kein Admin", "gesperrt", "gelöscht", "während der Anfrage"])
def test_cloud_target_cannot_be_connected_after_the_lockout(app, two_admins, how):
    admin, anna = two_admins
    asked = []

    class Drive(FakeDrive):
        def __call__(self, req):
            asked.append(req.url.host)
            if how == "während der Anfrage" and req.url.host == "oauth2.googleapis.com":
                _revoke(admin, "gesperrt")
            return super().__call__(req)
    app.state.ctx.backup.transport = httpx.MockTransport(Drive())
    admin.client.post("/api/backup/targets/gdrive/config", json={"client_id": "abc.example.test", "client_secret": "s"})
    state = httpx.URL(anna.client.post("/api/backup/targets/gdrive/connect").json()["url"]).params["state"]
    if how != "während der Anfrage":
        _revoke(admin, how)
    r = new_client(app).get(f"/api/backup/oauth/callback?state={state}&code=x", follow_redirects=False)
    assert "fehler" in r.headers["location"]
    assert bool(asked) == (how == "während der Anfrage")
    assert not admin.client.get("/api/backup/status").json()["targets"]["gdrive"]["connected"]


def _during_upload(monkeypatch, action) -> None:
    """action läuft, nachdem der Inhalt gelesen ist und bevor er gespeichert wird."""
    real = routes_docs._read_upload_form

    async def read(request, c, room):
        got = await real(request, c, room)
        await anyio.to_thread.run_sync(action)
        return got
    monkeypatch.setattr(routes_docs, "_read_upload_form", read)


def _count(app) -> tuple[int, int]:
    with app.state.ctx.db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    return n, sum(p.is_file() for p in app.state.ctx.settings.files_dir.rglob("*"))


def test_upload_is_dropped_when_the_user_is_locked_out_meanwhile(app, family, monkeypatch):
    admin, anna = family
    _during_upload(monkeypatch, lambda: _revoke(admin, "gesperrt"))
    assert anna.upload("shared").status_code == 401
    assert _count(app) == (0, 0)


def test_upload_is_dropped_when_the_upload_key_is_revoked_meanwhile(app, admin, monkeypatch):
    token = admin.client.post("/api/upload-token").json()["token"]

    def send():
        return new_client(app).post("/api/inbox", headers={"Authorization": f"Bearer {token}"},
                                    files=[("files", ("a.jpg", jpeg_bytes(unique=True), "image/jpeg"))])
    assert send().status_code == 200
    app.state.ctx.ocr.wait(120)
    before = _count(app)
    _during_upload(monkeypatch, lambda: admin.client.delete("/api/upload-token"))
    assert send().status_code == 401
    assert _count(app) == before


def _server(answer) -> int:
    """Antwortet auf eine Verbindung mit answer(socket)."""
    s = socket.create_server(("127.0.0.1", 0))

    def run():
        with s, s.accept()[0] as k:
            k.recv(100)
            try:
                answer(k)
            except OSError:
                pass  # aufgelegt
    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1]


def test_virus_server_cannot_trickle_its_answer_forever(monkeypatch):
    monkeypatch.setattr(virusscan, "TIMEOUT", 1)

    def trickle(k):
        for _ in range(100):
            k.sendall(b" ")
            time.sleep(0.1)
    start = time.monotonic()
    with pytest.raises(virusscan.Unavailable):
        virusscan.ping("127.0.0.1", _server(trickle))
    assert time.monotonic() - start < 5


def test_virus_server_cannot_send_an_endless_answer():
    def flood(k):
        for _ in range(1000):
            k.sendall(b"x" * 65536)
    with pytest.raises(virusscan.Unavailable, match="nicht von ClamAV"):
        virusscan.ping("127.0.0.1", _server(flood))


def test_one_session_does_not_occupy_all_threads(app, family, monkeypatch):
    """50 langsame Anfragen eines Geräts: Die anderen melden sich trotzdem an und sehen ihre Belege."""
    admin, anna = family
    release, running, most = threading.Event(), [], []

    def slow(*args, **kwargs):
        running.append(1)
        most.append(len(running))
        release.wait(20)
        running.pop()
        return []
    real = routes_docs._visible
    monkeypatch.setattr(routes_docs, "_visible", lambda c, user, *a, **k: (slow if user.id == 2 else real)(c, user, *a, **k))

    async def run():
        def browser(person):
            return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, timeout=60,
                                     cookies={COOKIE: person.client.cookies[COOKIE]})
        async with browser(anna) as a, browser(admin) as b, anyio.create_task_group() as tasks:
            codes = []

            async def ask():
                codes.append((await a.get("/api/docs")).status_code)
            for _ in range(50):
                tasks.start_soon(ask)
            await anyio.sleep(1)
            try:
                with anyio.fail_after(10):
                    assert (await b.get("/api/status")).status_code == 200
                    assert (await b.get("/api/docs")).status_code == 200
                    assert (await b.get("/healthz")).status_code == 200
            finally:
                release.set()
        return codes
    assert anyio.run(run) == [200] * 50
    assert max(most) == MAX_PARALLEL


@pytest.mark.parametrize("how", ["gesperrt", "Gerät entfernt"])
def test_running_zip_export_ends_with_the_lockout(app, family, monkeypatch, how):
    """Die ZIP entsteht beim Herunterladen. Wer langsam liest, bekäme sonst noch lange nach der Sperre private Belege."""
    admin, anna = family
    for title in ("A", "B", "C"):
        assert anna.upload("private", title=title).status_code == 200
    app.state.ctx.ocr.wait(120)
    real, built = routes_docs._doc_pdf, []

    def pdf(*a):
        built.append(1)
        if len(built) == 1:
            if how == "gesperrt":
                _revoke(admin, how)
            else:
                key = admin.client.get("/api/users/2/passkeys").json()["passkeys"][0]["id"]
                assert admin.client.delete(f"/api/users/2/passkeys/{key}").status_code == 200
        return real(*a)
    monkeypatch.setattr(routes_docs, "_doc_pdf", pdf)
    r = anna.client.get("/api/docs/export.zip")
    assert r.status_code == 200 and len(built) == 1
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    note = "UNVOLLSTÄNDIG - während des Exports abgemeldet"
    assert [n for n in z.namelist() if not n.endswith(".pdf")] == [f"{note}.txt", "Übersicht.csv"] and len(z.namelist()) == 3
    rows = z.read("Übersicht.csv").decode().splitlines()
    assert len(rows) == 3 and rows[2] == note  # Kopfzeile, ein Beleg, Hinweis: nichts über die übrigen Belege


def test_backup_download_ends_with_the_lockout(app, two_admins, settings, monkeypatch):
    admin, anna = two_admins
    assert admin.client.post("/api/backup/passphrase", json={"passphrase": "eine lange Passphrase"}).status_code == 200
    real = backup.create_backup

    def slow(*a):
        path = real(*a)
        _revoke(admin, "gesperrt")
        return path
    monkeypatch.setattr(backup, "create_backup", slow)
    assert anna.client.get("/api/backup/download").status_code == 401
    assert not list(settings.data_dir.glob("slipsnap-dl-*"))


def test_many_zip_exports_do_not_occupy_all_threads(app, family, monkeypatch):
    admin, anna = family
    assert anna.upload("private").status_code == 200
    app.state.ctx.ocr.wait(120)
    release, running, most, lock = threading.Event(), [], [], threading.Lock()

    def slow(c, user, doc):
        with lock:
            running.append(1)
            most.append(len(running))
        release.wait(20)
        with lock:
            running.pop()
        raise HTTPException(404)
    monkeypatch.setattr(routes_docs, "_export_now", slow)

    async def run():
        def browser(person):
            return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, timeout=60,
                                     cookies={COOKIE: person.client.cookies[COOKIE]})
        async with browser(anna) as a, browser(admin) as b, anyio.create_task_group() as tasks:
            codes = []

            async def ask():
                codes.append((await a.get("/api/docs/export.zip")).status_code)
            for _ in range(60):
                tasks.start_soon(ask)
            await anyio.sleep(2)
            try:
                with anyio.fail_after(10):
                    assert (await b.get("/api/status")).status_code == 200
                    assert (await b.get("/api/docs")).status_code == 200
            finally:
                release.set()
        return codes
    assert anyio.run(run) == [200] * 60
    assert max(most) == 2
