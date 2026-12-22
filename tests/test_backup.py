from __future__ import annotations

import gzip
import io
import json
import tarfile
import time
import tracemalloc
import zipfile
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from pypdf import PdfReader

from app import backup, backup_crypto, cloud, trash
from conftest import Person, new_client

PASS = "korrekt-pferd-batterie"


def test_backup_crypto_roundtrip_and_tamper(tmp_path):
    salt = b"s" * 16
    key = backup_crypto.derive_key(PASS, salt)
    data = bytes(range(256)) * 9000  # > 2 Chunks
    buf = io.BytesIO()
    w = backup_crypto.EncryptingWriter(buf, key, salt)
    w.write(data)
    w.close()
    raw = buf.getvalue()

    def reader(blob, pw):
        f = io.BytesIO(blob)
        hsalt, t, m, p, head = backup_crypto.read_header(f)
        return backup_crypto.DecryptingReader(f, backup_crypto.derive_key(pw, hsalt, t, m, p), head)

    r = reader(raw, PASS)
    assert r.read() == data and r.done
    with pytest.raises(backup_crypto.BackupError):  # abgeschnitten
        reader(raw[:-100], PASS).read()
    with pytest.raises(backup_crypto.BackupError):  # falsche Passphrase
        reader(raw, "falsch-falsch-falsch").read()


def test_export_pdf_and_zip(admin):
    d = admin.upload("private", title="Stromrechnung", doc_date="2026-03-05").json()
    r = admin.client.get(f"/api/docs/{d['id']}/export.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(r.content)).pages) == 1
    admin.upload("shared", doc_date="2025-01-02")
    r = admin.client.get("/api/docs/export.zip?year=2026")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert len([n for n in names if n.endswith(".pdf")]) == 1
    assert "Übersicht.csv" in names
    assert "Stromrechnung" in z.read("Übersicht.csv").decode("utf-8-sig")


def test_backup_requires_admin_and_passphrase(family):
    admin, anna = family
    assert anna.client.get("/api/backup/status").status_code == 403
    assert admin.client.post("/api/backup/run").status_code == 400
    assert admin.client.post("/api/backup/passphrase", json={"passphrase": "kurz"}).status_code == 422
    assert admin.client.post("/api/backup/passphrase", json={"passphrase": PASS}).status_code == 200
    st = admin.client.get("/api/backup/status").json()
    key = backup.backup_config(admin.client.app.state.ctx)["key"]
    assert st["passphrase_set"] and key not in json.dumps(st) and '"key"' not in json.dumps(st)


def test_backup_download_and_restore(app, settings, family):
    admin, anna = family
    priv = admin.upload("private", title="Geheim").json()
    shared = anna.upload("shared", title="Familie").json()
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    r = admin.client.get("/api/backup/download")
    assert r.status_code == 200
    blob = r.content
    assert blob.startswith(backup_crypto.MAGIC) and b"Geheim" not in blob

    # Nach dem Backup: Beleg löschen, dann zurückspielen
    assert admin.client.delete(f"/api/docs/{priv['id']}").status_code == 200
    bad = admin.client.post("/api/backup/restore", data={"passphrase": "falsch-falsch-falsch"},
                            files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert bad.status_code == 400
    ok = admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                           files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert ok.status_code == 200, ok.text
    # Sitzungen sind ungültig
    assert admin.client.get("/api/docs").status_code == 401
    assert admin.login().status_code == 200
    docs = {d["meta"]["title"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert {"Geheim", "Familie"} <= docs
    assert admin.client.get(f"/api/docs/{priv['id']}/pages/1").status_code == 200
    assert anna.login().status_code == 200
    docs = {d["meta"]["title"] for d in anna.client.get("/api/docs").json()["documents"]}
    assert "Familie" in docs and "Geheim" not in docs
    assert list((settings.backups_dir).glob("pre-restore-*"))


def test_restore_on_fresh_install(tmp_path, settings, admin):
    admin.upload("private", title="Alt")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content

    from app.config import Settings
    from app.main import create_app
    from conftest import new_client
    s2 = Settings(data_dir=tmp_path / "neu", master_key_file=tmp_path / "neu-keys" / "master.key",
                  rp_id=settings.rp_id, rp_name="SlipSnap", origin=settings.origin, version="test",
                  max_upload_mb=5, session_days=1)
    app2 = create_app(s2, start_scheduler=False)
    c = new_client(app2)
    r = c.post("/api/backup/restore", data={"passphrase": PASS},
               files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 200, r.text
    # Gleicher Passkey funktioniert auf der neuen Installation
    admin.client = new_client(app2)
    assert admin.login().status_code == 200
    assert [d["meta"]["title"] for d in admin.client.get("/api/docs").json()["documents"]] == ["Alt"]
    # Danach ist Wiederherstellen ohne Anmeldung gesperrt
    r = new_client(app2).post("/api/backup/restore", data={"passphrase": PASS},
                              files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 401
    app2.state.ctx.ocr.wait(60)


@pytest.mark.parametrize("case", ["setup_finished", "admin_removed"])
def test_restore_checks_permission_again_before_replacing(app, settings, monkeypatch, case):
    """Eine offen gehaltene Anfrage darf nichts mehr ersetzen, wenn das Recht dazu inzwischen weg ist."""
    c = app.state.ctx
    owner = Person(app)

    def extract(f, passphrase, staging):
        (staging / "keys").mkdir(parents=True)
        (staging / "keys" / "master.key").write_text("00" * 32)
        if case == "setup_finished":
            assert owner.setup().status_code == 200
        return {}

    def wait(timeout=None):
        if case == "admin_removed":  # auch das Warten auf laufende Aufträge dauert bis zu 5 Minuten
            c.sessions.delete_user(1)

    if case == "admin_removed":
        assert owner.setup().status_code == 200
    applied = []
    monkeypatch.setattr(backup, "extract", extract)
    monkeypatch.setattr(backup, "apply", lambda *a: applied.append(a))
    monkeypatch.setattr(c.ocr, "wait", wait)
    client = new_client(app) if case == "setup_finished" else owner.client
    r = client.post("/api/backup/restore", data={"passphrase": PASS},
                    files={"file": ("b.slipsnap", b"x", "application/octet-stream")})
    assert r.status_code == 401 and not applied
    assert app.state.ctx is c and not c.backup._stop.is_set()
    assert not (settings.data_dir / ".restore-staging").exists()


@pytest.mark.parametrize("scheduler", [True, False])
def test_restore_restarts_background_services(settings, monkeypatch, scheduler):
    """Backup-Zeitplan, E-Mail-Import und Papierkorb laufen nach dem Wiederherstellen mit den neuen Daten weiter."""
    from app.main import create_app
    monkeypatch.setattr(backup, "extract", lambda f, passphrase, staging: {})
    monkeypatch.setattr(backup, "prepare", lambda *a: None)
    monkeypatch.setattr(backup, "apply", lambda *a: None)
    purged = []
    monkeypatch.setattr(trash, "purge", purged.append)
    app = create_app(settings, start_scheduler=scheduler)
    old = app.state.ctx
    try:
        r = new_client(app).post("/api/backup/restore", data={"passphrase": PASS},
                                 files={"file": ("b.slipsnap", b"x", "application/octet-stream")})
        assert r.status_code == 200, r.text
        new = app.state.ctx
        assert new is not old
        for name in ("backup", "mail", "trash"):
            assert getattr(old, name)._stop.is_set(), name
            thread = getattr(new, name)._thread
            assert (thread is not None and thread.is_alive()) if scheduler else thread is None, name
        time.sleep(0.3)
        # nicht gleich endgültig löschen: vielleicht soll das alte Backup einen Beleg aus dem Papierkorb retten
        assert purged == ([old] if scheduler else [])
    finally:
        for ctx in (old, app.state.ctx):
            for service in (ctx.backup, ctx.mail, ctx.trash):
                service.stop()


@pytest.mark.parametrize("step", ["mkdir", "copy2", "chmod"])
def test_failed_restore_keeps_everything_running(app, admin, settings, monkeypatch, step):
    """Scheitert das Ersetzen (z. B. volle Platte), läuft der Server mit den bisherigen Daten unverändert weiter."""
    admin.upload("shared", title="Bleibt")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    c = app.state.ctx

    def full(*_, **__):
        raise OSError(28, "No space left on device")

    wait = c.ocr.wait

    def then_full(*args):  # erst nach dem Entpacken
        wait(*args)
        monkeypatch.setattr(*{"mkdir": (Path, "mkdir"), "copy2": (backup.shutil, "copy2"),
                              "chmod": (backup.os, "chmod")}[step], full)

    monkeypatch.setattr(c.ocr, "wait", then_full)
    with pytest.raises(OSError):
        admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                          files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    monkeypatch.undo()
    assert app.state.ctx is c and not any(s._stop.is_set() for s in (c.backup, c.mail, c.trash))
    assert [d["meta"]["title"] for d in admin.client.get("/api/docs").json()["documents"]] == ["Bleibt"]
    assert not (settings.data_dir / ".restore-staging").exists()
    assert not settings.master_key_file.with_suffix(".tmp").exists()


def test_failed_backup_leaves_nothing_behind(app, admin, settings, monkeypatch):
    """Der Rest eines an der vollen Platte gescheiterten Backups hielte sie bis zum Neustart voll."""
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup, "_add_bytes", full)
    with pytest.raises(OSError):
        admin.client.get("/api/backup/download")
    assert not list(settings.data_dir.glob("slipsnap-dl-*"))
    with pytest.raises(OSError):
        backup.create_backup(app.state.ctx, settings.data_dir / "auto")
    assert not list((settings.data_dir / "auto").iterdir())


def test_backup_download_leaves_nothing_behind(admin, settings):
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    for range_, status in ((None, 200), ("bytes=0-10", 206), ("bytes=99999999999-", 416), ("bytes=x", 400)):
        r = admin.client.get("/api/backup/download", headers={"Range": range_} if range_ else {})
        assert r.status_code == status
        assert not list(settings.data_dir.glob("slipsnap-dl-*")), range_


def test_start_removes_leftover_transfer_files(settings):
    from app.main import create_app
    (settings.data_dir / "slipsnap-dl-alt").mkdir(parents=True)
    (settings.data_dir / "slipsnap-dl-alt" / "b.slipsnap").write_bytes(b"x")
    (settings.data_dir / "slipsnap-restore-alt").write_bytes(b"x")
    create_app(settings, start_scheduler=False)
    assert not list(settings.data_dir.glob("slipsnap-dl-*")) and not list(settings.data_dir.glob("slipsnap-restore-*"))
    assert settings.db_path.exists()


class FakeDrive:
    """Minimaler Google-Drive- und Token-Server für httpx.MockTransport."""

    def __init__(self):
        self.files: dict[str, tuple[str, bytes]] = {}
        self.uploads: dict[str, dict] = {}
        self.n = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        u = req.url
        if u.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600})
        if u.path.endswith("/about"):
            return httpx.Response(200, json={"user": {"emailAddress": "rene@example.test"}})
        if u.path == "/drive/v3/files" and req.method == "GET":
            q = u.params.get("q", "")
            if "mimeType='application/vnd.google-apps.folder'" in q:
                items = [{"id": k, "name": v[0]} for k, v in self.files.items() if v[0] == "SlipSnap Backups"]
            else:
                items = [{"id": k, "name": v[0], "size": str(len(v[1])), "createdTime": "2026-12-16T03:00:00Z"}
                         for k, v in self.files.items() if v[0] != "SlipSnap Backups"]
            return httpx.Response(200, json={"files": items})
        if u.path == "/drive/v3/files" and req.method == "POST":
            self.n += 1
            fid = f"f{self.n}"
            self.files[fid] = (json.loads(req.content)["name"], b"")
            return httpx.Response(200, json={"id": fid})
        if u.path == "/upload/drive/v3/files" and req.method == "POST":
            self.n += 1
            uid = f"u{self.n}"
            self.uploads[uid] = {"name": json.loads(req.content)["name"], "data": b""}
            return httpx.Response(200, headers={"Location": f"https://www.googleapis.com/upload/drive/v3/files?upload_id={uid}"})
        if u.path == "/upload/drive/v3/files" and req.method == "PUT":
            up = self.uploads[u.params["upload_id"]]
            up["data"] += req.content
            total = req.headers["Content-Range"].split("/")[1]
            if total != "*" and len(up["data"]) == int(total):
                self.n += 1
                self.files[f"f{self.n}"] = (up["name"], up["data"])
                return httpx.Response(200, json={"id": f"f{self.n}"})
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(up['data']) - 1}"})
        if u.path.startswith("/drive/v3/files/") and req.method == "GET":
            fid = u.path.rsplit("/", 1)[1]
            if fid not in self.files:
                return httpx.Response(404, json={})
            if u.params.get("alt") == "media":
                return httpx.Response(200, content=self.files[fid][1])
            return httpx.Response(200, json={"id": fid, "trashed": False})
        if u.path.startswith("/drive/v3/files/") and req.method == "DELETE":
            self.files.pop(u.path.rsplit("/", 1)[1], None)
            return httpx.Response(204)
        return httpx.Response(404, json={"error": str(u)})


def test_google_drive_flow(app, admin):
    c = app.state.ctx
    fake = FakeDrive()
    c.backup.transport = httpx.MockTransport(fake)
    cl = admin.client
    cl.post("/api/backup/passphrase", json={"passphrase": PASS})
    assert cl.post("/api/backup/targets/gdrive/connect").status_code == 400  # nicht konfiguriert
    assert cl.post("/api/backup/targets/gdrive/config", json={"client_id": "abc.apps.googleusercontent.com",
                                                             "client_secret": "geheim"}).status_code == 200
    url = cl.post("/api/backup/targets/gdrive/connect").json()["url"]
    state = httpx.URL(url).params["state"]
    assert "code_challenge" in url
    # Rückruf kommt ohne Cookie (SameSite=Strict) – muss trotzdem klappen
    from conftest import new_client
    r = new_client(app).get(f"/api/backup/oauth/callback?state={state}&code=xyz", follow_redirects=False)
    assert r.status_code == 303 and "verbunden=gdrive" in r.headers["location"]
    r = new_client(app).get(f"/api/backup/oauth/callback?state={state}&code=xyz", follow_redirects=False)
    assert "fehler" in r.headers["location"]  # nur einmal gültig
    st = cl.get("/api/backup/status").json()["targets"]["gdrive"]
    assert st["connected"] and st["account"] == "rene@example.test"

    admin.upload("private", title="Cloudbeleg")
    res = c.backup.run()
    assert res["ok"], res
    files = cl.get("/api/backup/targets/gdrive/files").json()["files"]
    assert len(files) == 1 and files[0]["name"].endswith(".slipsnap")
    stored = next(v[1] for v in fake.files.values() if v[0] == files[0]["name"])
    assert stored.startswith(backup_crypto.MAGIC) and b"Cloudbeleg" not in stored

    r = cl.post("/api/backup/targets/gdrive/restore", json={"file_id": files[0]["id"], "passphrase": PASS})
    assert r.status_code == 200, r.text
    assert cl.get("/api/docs").status_code == 401


def test_scheduler_tick(app, admin):
    c = app.state.ctx
    calls = []
    c.backup.run = lambda targets=None: calls.append(1)
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    assert not c.backup.tick(datetime(2026, 12, 16, 3, 5))  # ausgeschaltet
    r = admin.client.post("/api/backup/targets/server/schedule", json={"enabled": True, "hour": 3, "keep": 5})
    assert r.status_code == 200, r.text
    assert not c.backup.tick(datetime(2026, 12, 16, 2, 59))
    assert c.backup.tick(datetime(2026, 12, 16, 3, 1))
    assert not c.backup.tick(datetime(2026, 12, 16, 3, 30))  # nur einmal am Tag
    assert c.backup.tick(datetime(2026, 12, 17, 3, 0))
    assert len(calls) == 2


def test_onedrive_upload_prune_download(tmp_path, app):
    files: dict[str, tuple[str, bytes]] = {}
    sessions: dict[str, dict] = {}
    seen_auth = []

    def handler(req: httpx.Request) -> httpx.Response:
        u = req.url
        if u.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600})
        if u.host == "upload.example.test":
            seen_auth.append(req.headers.get("Authorization"))
            s = sessions[u.path.strip("/")]
            s["data"] += req.content
            if len(s["data"]) == int(req.headers["Content-Range"].split("/")[1]):
                files[f"i{len(files) + 1}"] = (s["name"], s["data"])
                return httpx.Response(201, json={})
            return httpx.Response(202, json={})
        p = u.path
        if p.endswith("/me"):
            return httpx.Response(200, json={"userPrincipalName": "rene@outlook.example"})
        if p.endswith(":/createUploadSession"):
            name = p.split("approot:/")[1].split(":/")[0]
            sid = f"s{len(sessions)}"
            sessions[sid] = {"name": name, "data": b""}
            return httpx.Response(200, json={"uploadUrl": f"https://upload.example.test/{sid}"})
        if p.endswith("/approot/children"):
            return httpx.Response(200, json={"value": [{"id": k, "name": v[0], "size": len(v[1])} for k, v in files.items()]})
        if p.endswith("/content"):
            return httpx.Response(200, content=files[p.split("/")[-2]][1])
        if req.method == "DELETE":
            files.pop(p.rsplit("/", 1)[1], None)
            return httpx.Response(204)
        return httpx.Response(404)

    prov = cloud.OneDrive(app.state.ctx.settings_store, httpx.MockTransport(handler))
    prov.save(client_id="cid", client_secret="sec")
    prov.exchange_code("code", "https://x/cb", "verifier")
    assert prov.status()["account"] == "rene@outlook.example"
    for i in range(4):
        f = tmp_path / f"SlipSnap-Backup-2026-12-1{i}_030000.slipsnap"
        f.write_bytes(b"x" * (cloud.UPLOAD_CHUNK + 10 + i))
        prov.upload(f)
    assert seen_auth and not any(seen_auth)  # Upload-URL bekommt kein Token
    assert prov.prune(2) == 2
    names = sorted(f["name"] for f in prov.list())
    assert names == ["SlipSnap-Backup-2026-12-12_030000.slipsnap", "SlipSnap-Backup-2026-12-13_030000.slipsnap"]
    dest = tmp_path / "dl"
    prov.download(prov.list()[0]["id"], dest)
    assert dest.stat().st_size > cloud.UPLOAD_CHUNK


def test_csv_formula_injection_is_neutralised():
    from app.routes_docs import csv_cell
    assert csv_cell("=HYPERLINK(\"http://x\")").startswith("'=")
    assert csv_cell("+1+1") == "'+1+1"
    assert csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert csv_cell("-12.50") == "-12.50"
    assert csv_cell("BILLA") == "BILLA"


def test_decompression_bomb_rejected():
    from PIL import Image as PImage

    from app.storage import UnsupportedFile, normalize_upload
    buf = io.BytesIO()
    PImage.new("1", (12000, 12000)).save(buf, "PNG")  # 144 MP, nur wenige KB
    with pytest.raises(UnsupportedFile):
        normalize_upload(buf.getvalue(), "image/png")


def test_upload_is_downscaled_and_recompressed():
    from PIL import Image

    from app import storage

    img = Image.new("RGB", (4032, 3024), "white")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=98)
    data, mime, thumb = storage.normalize_upload(buf.getvalue(), "image/jpeg")
    out = Image.open(io.BytesIO(data))
    assert mime == "image/jpeg" and max(out.size) == storage.STORE_MAX_SIDE and out.size == (3000, 2250)
    small = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(small, "PNG")
    assert Image.open(io.BytesIO(storage.normalize_upload(small.getvalue(), "image/png")[0])).size == (800, 600)


@pytest.mark.parametrize("cls", [cloud.OneDrive, cloud.GoogleDrive])
def test_cloud_file_id_is_url_encoded(app, tmp_path, cls):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.raw_path.decode()))
        return httpx.Response(204) if req.method == "DELETE" else httpx.Response(200, content=b"x")

    prov = cls(app.state.ctx.settings_store, httpx.MockTransport(handler))
    prov.save(client_id="cid", refresh_token="rt", access_token="at", expires_at=time.time() + 3600)
    evil = "../../me?x=1#/y"
    prov.download(evil, tmp_path / "dl")
    prov.delete(evil)
    assert len(seen) == 2
    for _, path in seen:
        assert "../" not in path and "?x=1" not in path and "#" not in path
        assert "..%2F..%2Fme%3Fx%3D1%23%2Fy" in path


def test_restore_limits(app, admin, settings, monkeypatch, tmp_path):
    from app import routes_backup

    admin.upload("private", title="Gross")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content

    # Upload-Limit: zu große Datei wird mit 413 abgewiesen, nichts bleibt liegen
    monkeypatch.setattr(backup, "MAX_RESTORE_UPLOAD", len(blob) - 1)
    monkeypatch.setattr(routes_backup, "_FORM_SLACK", 0)
    r = admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                          files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 413 and "zu groß" in r.json()["detail"]
    assert not list(settings.data_dir.glob("slipsnap-restore-*"))
    assert not (settings.data_dir / ".restore-staging").exists()

    # auch ohne (oder mit falscher) Content-Length: beim Lesen gezählt
    import asyncio

    async def chunks():
        for _ in range(5):
            yield b"x" * 100

    async def drain():
        return [c async for c in routes_backup._limited(chunks(), 250)]
    with pytest.raises(Exception) as exc:
        asyncio.run(drain())
    assert getattr(exc.value, "status_code", None) == 413
    monkeypatch.undo()

    # Entpack-Limit
    monkeypatch.setattr(backup, "MAX_RESTORE_TOTAL", 1000)
    with pytest.raises(backup_crypto.BackupError, match="zu groß"):
        backup.extract(io.BytesIO(blob), PASS, tmp_path / "staging")
    monkeypatch.undo()
    assert backup.extract(io.BytesIO(blob), PASS, tmp_path / "staging")["documents"] == 1


def test_backup_header_argon2_params_capped():
    import struct

    salt = b"s" * 16
    ok = backup_crypto._header(salt, backup_crypto.T_COST, backup_crypto.M_COST, backup_crypto.PAR)
    assert backup_crypto.read_header(io.BytesIO(ok))[1:4] == (backup_crypto.T_COST, backup_crypto.M_COST, backup_crypto.PAR)
    for t, m, p in ((backup_crypto.MAX_T_COST + 1, backup_crypto.M_COST, 1),
                    (3, backup_crypto.MAX_M_COST + 1, 1),
                    (3, 1024 * 1024, 2),  # 1 GiB
                    (3, backup_crypto.M_COST, backup_crypto.MAX_PAR + 1)):
        head = backup_crypto.MAGIC + salt + struct.pack(">BIB", t, m, p)
        with pytest.raises(backup_crypto.BackupError):
            backup_crypto.read_header(io.BytesIO(head))


@pytest.mark.parametrize("kind", ["x", "g", "X", "L", "K", "S", "viele", "manifest", "schlüssel"])
def test_extract_does_not_buffer_tar_headers(tmp_path, kind):
    """Zusatzköpfe, Millionen leerer Einträge und riesige Einzeldateien dürfen den Speicher nicht füllen."""
    def head(typ, size=0, name="files/a"):
        info = tarfile.TarInfo(name)
        info.type, info.size = typ.encode(), size
        return info.tobuf(tarfile.USTAR_FORMAT)

    size = 16 * 1024 * 1024
    if kind == "viele":
        raw = head("5") * 20000
    elif kind == "S":  # Byte 482 bzw. 504: ein weiterer Block mit Sparse-Angaben folgt
        first = bytearray(head("S"))
        first[482] = 1
        first[148:156] = b"%06o\0 " % tarfile.calc_chksums(bytes(first))[0]
        raw = bytes(first) + (b"00000000001\0" * 42 + b"\1" + bytes(7)) * 4000 + bytes(512)
    elif kind in ("manifest", "schlüssel"):  # werden ganz gelesen
        big, small = ("manifest.json", "keys/master.key")[::1 if kind == "manifest" else -1]
        raw = head("0", size, big) + bytes(size) + head("0", 0, small) + head("0", 0, "db/slipsnap.db")
    else:
        raw = head(kind, size) + bytes(size) + head("0")
    salt, params = b"s" * 16, (1, 8, 1)
    buf = io.BytesIO()
    w = backup_crypto.EncryptingWriter(buf, backup_crypto.derive_key(PASS, salt, *params), salt, *params)
    w.write(gzip.compress(raw + bytes(1024), 0))
    w.close()
    buf.seek(0)
    tracemalloc.start()
    try:
        with pytest.raises(backup_crypto.BackupError, match="unvollständig" if kind == "viele" else "beschädigt"):
            backup.extract(buf, PASS, tmp_path / "staging")
        assert tracemalloc.get_traced_memory()[1] < 6 * 1024 * 1024
    finally:
        tracemalloc.stop()
