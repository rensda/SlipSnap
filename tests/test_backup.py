from __future__ import annotations

import gzip
import io
import json
import tarfile
import threading
import time
import tracemalloc
import zipfile
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import sqlcipher3
from pypdf import PdfReader

from app import backup, backup_crypto, cloud, routes_docs, trash
from app.deps import CurrentUser
from app.sessions import COOKIE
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


def test_restore_of_older_backup_migrates(app, settings, family):
    """Backup aus der Zeit vor Migration 12: beim Einspielen kommt die Datenbank auf den aktuellen Stand."""
    admin, _ = family
    c = admin.client
    cat = c.post("/api/categories", json={"name": "Hund", "color": "#123456"}).json()["id"]
    doc = admin.upload("shared", title="Tierarzt", category_id=str(cat)).json()["id"]
    c.post("/api/filters", json={"name": "Hund", "params": f"category={cat}"})
    with app.state.ctx.db.transaction() as conn:  # Stand vor Migration 12
        conn.execute("CREATE TABLE alt (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
                     "color TEXT NOT NULL DEFAULT '#8E8E93', sort INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO alt SELECT id, name, color, sort FROM categories")
        conn.execute("DROP TABLE categories")
        conn.execute("ALTER TABLE alt RENAME TO categories")
        conn.execute("DELETE FROM doc_types WHERE key='Pfandbon'")  # Migration 13
        conn.execute("DROP TABLE deposit_types")
        conn.execute("DELETE FROM schema_version WHERE version > 11")
    c.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = c.get("/api/backup/download").content
    r = c.post("/api/backup/restore", data={"passphrase": PASS}, files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 200 and r.json()["manifest"]["schema_version"] == 11
    assert app.state.ctx.db.current_version() >= 13
    assert admin.login().status_code == 200
    assert c.get("/api/docs/types").json()["deposits"] == ["Pfandbon"]
    assert c.get(f"/api/docs/{doc}").json()["category"] == {"id": cat, "name": "Hund", "color": "#123456"}
    assert c.get("/api/filters").json()["filters"][0]["params"] == f"category={cat}"
    c.delete(f"/api/categories/{cat}")
    assert c.post("/api/categories", json={"name": "Schule"}).json()["id"] > cat
    assert c.get(f"/api/docs/{doc}").json()["category"] is None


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
    # mit Komma statt Strichpunkt als Trennzeichen geöffnet, beginnt mitten im Text eine neue Zelle
    assert csv_cell("Shop,=1+41,Shop") == "Shop,'=1+41,Shop"
    assert csv_cell('Shop; "=1+41"') == "Shop; \"'=1+41\""
    assert csv_cell("a\n@SUM(A1)\t=A1") == "a\n'@SUM(A1)\t'=A1"
    assert csv_cell("Shop|\"=1+41") == "Shop|\"'=1+41"
    assert csv_cell("a,-2+3+cmd|' /C calc'!A0") == "a,'-2+3+cmd|' /C calc'!A0"
    assert csv_cell("a,-{1;2}+cmd|' /C calc'!A0") == "a,'-{1;2}+cmd|' /C calc'!A0"
    assert csv_cell("a,-\"x;y\"+cmd|' /C calc'!A0") == "a,'-\"x;y\"+cmd|' /C calc'!A0"
    assert csv_cell('a;+WEBSERVICE ("http://x")') == "a;'+WEBSERVICE (\"http://x\")"
    assert csv_cell("a\n-Blatt!A1, -5") == "a\n'-Blatt!A1, -5"
    for harmless in ("Milch, -20%", "Tel, +43 1 2345", "- Brot\n- Milch, Eier", "1,5 = 2", "Fischer & Co, Wien",
                     "Betrag: 5,- (bar)", "Hut 5,-/Stk (neu)", "19,-!", "je 3,- 'Aktion'", 'Preis 12,-"',
                     "Lager, -18° (tiefgekühlt)", "Einkauf\n- Milch (1 l)\n- Opa's Käse"):
        assert csv_cell(harmless).lstrip("'") == harmless
    start = time.monotonic()
    csv_cell(",-" * 50_000)
    csv_cell("," + " " * 100_000 + "x")
    csv_cell(",-(" * 50_000)
    csv_cell("a (" + " " * 100_000)
    assert time.monotonic() - start < 1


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


def test_unpacking_stops_before_the_disk_is_full(app, admin, monkeypatch, tmp_path):
    """Mit gzip gepackt wird aus einer kleinen Datei ein Vielfaches; die Prüfung vor dem Upload sieht das nicht."""
    admin.upload("private")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    usage = type("Usage", (), {"free": backup.RESERVE // 2 - 1})
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: usage)
    with pytest.raises(backup_crypto.BackupError, match="Speicherplatz"):
        backup.extract(io.BytesIO(blob), PASS, tmp_path / "staging")


def test_restore_with_busy_ocr_leaves_nothing_behind(app, admin, settings, monkeypatch):
    """Im entpackten Backup liegt der Master-Schlüssel im Klartext."""
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content

    def busy(timeout=None):
        assert (settings.data_dir / ".restore-staging" / "keys" / "master.key").exists()
        raise TimeoutError
    with monkeypatch.context() as m:
        m.setattr(app.state.ctx.ocr, "wait", busy)
        r = admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                              files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 503 and "Texterkennung" in r.json()["detail"]
    assert not (settings.data_dir / ".restore-staging").exists()
    assert admin.client.get("/api/docs").status_code == 200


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


def test_backup_is_not_compressed_and_old_gzip_backups_still_restore(app, admin, monkeypatch, tmp_path):
    """Datenbank und Belege sind schon verschlüsselt, gzip kostet nur Zeit. Ältere Backups sind noch damit gepackt."""
    admin.upload("private", title="Alt")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    modes = []
    real = backup.tarfile.open

    def spy(*a, mode, **k):
        modes.append(mode)
        return real(*a, mode=mode, **k)

    def old_format(*a, mode, **k):
        return real(*a, mode="w|gz", **k)

    monkeypatch.setattr(backup.tarfile, "open", spy)
    new = admin.client.get("/api/backup/download").content
    assert modes == ["w|"]
    monkeypatch.setattr(backup.tarfile, "open", old_format)
    old = admin.client.get("/api/backup/download").content
    monkeypatch.undo()
    for i, blob in enumerate((new, old)):
        staging = tmp_path / f"staging{i}"
        assert backup.extract(io.BytesIO(blob), PASS, staging)["documents"] == 1
        assert len(list(staging.rglob("*.bin"))) == 2  # Seite und Vorschaubild
    r = admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                          files={"file": ("alt.slipsnap", old, "application/octet-stream")})
    assert r.status_code == 200, r.text


def test_restore_when_archive_ends_at_block_boundary(app, admin, tmp_path):
    """Hinter dem Ende-Zeichen des Archivs steht noch Füllmaterial. Liegt es allein im letzten verschlüsselten
    Block, darf das Backup trotzdem nicht als unvollständig gelten."""
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    first = tmp_path / "first"
    backup.extract(io.BytesIO(admin.client.get("/api/backup/download").content), PASS, first)
    parts = {p.relative_to(first).as_posix(): p.read_bytes() for p in first.rglob("*") if p.is_file()}
    used = sum(512 + -(-len(d) // 512) * 512 for d in parts.values()) + 512
    record, chunk = backup.tarfile.RECORDSIZE, backup_crypto.CHUNK
    # Füllgröße: Ende-Zeichen am Schluss eines tar-Satzes, Grenze der Verschlüsselung im Satz danach
    fill = next(n for n in range(0, 20 * chunk, 512)
                if (used + n + 512) % record == 0 and -(used + n + 512) % chunk < record)
    parts["files/ab/x.bin"] = b"x" * fill
    salt, out = b"s" * 16, io.BytesIO()
    enc = backup_crypto.EncryptingWriter(out, backup_crypto.derive_key(PASS, salt), salt)
    with backup.tarfile.open(fileobj=enc, mode="w|") as tar:
        for name, data in parts.items():
            backup._add_bytes(tar, name, data)
    enc.close()
    assert "documents" in backup.extract(io.BytesIO(out.getvalue()), PASS, tmp_path / "second")
    with pytest.raises(backup_crypto.BackupError):  # wirklich abgeschnitten fällt weiterhin auf
        backup.extract(io.BytesIO(out.getvalue()[:-100]), PASS, tmp_path / "third")


def _old_copies(c, days, size=1000):
    auto = c.backup.local_dir()
    auto.mkdir(parents=True, exist_ok=True)
    files = [auto / f"SlipSnap-Backup-2026-01-0{d}_030000.slipsnap" for d in days]
    for f in files:
        f.write_bytes(b"x" * size)
    return files


def _disk(monkeypatch, free):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: usage(1, 1, free()))


def test_backup_stops_before_the_disk_is_full(app, admin, monkeypatch):
    """Auf einer vollen Platte lässt sich die Datenbank nicht mehr öffnen – dann wäre SlipSnap für alle weg."""
    c = app.state.ctx
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    admin.upload("shared")
    auto = c.backup.local_dir()
    old = _old_copies(c, (1, 2, 3))

    # Auch ohne die älteren Kopien reicht es nicht: klare Meldung, nichts wird gelöscht
    _disk(monkeypatch, lambda: backup.RESERVE)
    res = c.backup.run([])
    assert not res["ok"] and "Zu wenig Speicherplatz" in res["error"]
    assert sorted(auto.iterdir()) == old
    r = admin.client.get("/api/backup/download")
    assert r.status_code == 503 and "Zu wenig Speicherplatz" in r.json()["detail"]
    assert not list(c.settings.data_dir.glob("slipsnap-dl-*"))

    # Reicht es ohne die älteste, geht nur diese
    _disk(monkeypatch, lambda: backup._space_needed(c.settings) - 500 + 1000 * sum(not f.exists() for f in old))
    monkeypatch.setattr(backup, "prune_local", lambda *a, **k: None)
    assert c.backup.run([])["ok"]
    assert [f for f in old if f.exists()] == old[1:]


def test_half_written_backup_is_removed(app, admin, settings, monkeypatch):
    c = app.state.ctx
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    admin.upload("shared")
    auto = c.backup.local_dir()

    # Etwas anderes füllt die Platte, während das Backup läuft
    free = iter([100 * backup.GIB])
    _disk(monkeypatch, lambda: next(free, 1000))
    res = c.backup.run([])
    assert not res["ok"] and "Zu wenig Speicherplatz" in res["error"] and not list(auto.iterdir())
    monkeypatch.undo()

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(backup.bc.EncryptingWriter, "_emit", full)
    assert not c.backup.run([])["ok"] and not list(auto.iterdir())
    monkeypatch.undo()

    # Reste eines abgebrochenen Laufs (Container neu gestartet) verschwinden beim Start,
    # und zwar bevor die Datenbank geöffnet wird: auf einer vollen Platte ginge das sonst nicht.
    (auto / "SlipSnap-Backup-2026-01-04_030000.part").write_bytes(b"halb")
    keep = _old_copies(c, (5,))
    for name in ("slipsnap-dl-abc", ".restore-staging"):
        (settings.data_dir / name).mkdir()
        (settings.data_dir / name / "x").write_bytes(b"halb")
    (settings.data_dir / "slipsnap-restore-abc").write_bytes(b"halb")
    from app import main
    real, seen = main.AppContext.create, []

    def create(s):
        seen.append(sorted(p.name for p in s.data_dir.iterdir() if p.name.startswith((".restore", "slipsnap-"))))
        return real(s)
    monkeypatch.setattr(main.AppContext, "create", create)
    main.create_app(settings, start_scheduler=False)
    assert seen == [[]] and sorted(auto.iterdir()) == keep


def test_failed_upload_leaves_no_files(app, admin, settings, monkeypatch):
    """Platte voll beim Speichern der zweiten Seite: weder die erste Seite noch eine halbe Datei bleibt liegen."""
    import os

    from conftest import jpeg_bytes

    real, calls = os.fsync, []

    def fsync(fd):
        calls.append(fd)
        if len(calls) == 3:  # Seite 1, Vorschaubild 1, Seite 2
            raise OSError(28, "No space left on device")
        real(fd)
    monkeypatch.setattr("app.storage.os.fsync", fsync)
    files = [("files", (f"{i}.jpg", jpeg_bytes(unique=True), "image/jpeg")) for i in range(2)]
    with pytest.raises(OSError):
        admin.client.post("/api/docs", data={"visibility": "shared"}, files=files)
    assert not [p for p in settings.files_dir.rglob("*") if p.is_file()]


def _multipart(blob, **fields):
    """Formular von Hand, damit sich beliebige Teile und Abbrüche nachstellen lassen."""
    b = "grenze123"
    head = "".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
    head += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="b.slipsnap"\r\n' \
            "Content-Type: application/octet-stream\r\n\r\n"
    return head.encode() + blob + f"\r\n--{b}--\r\n".encode(), {"Content-Type": f"multipart/form-data; boundary={b}"}


def _leftovers(settings):
    return [p.name for p in settings.data_dir.iterdir() if p.name.startswith((".restore", "slipsnap-", "tmp"))]


def test_restore_upload_does_not_use_tmp(app, admin, settings, tmp_path, monkeypatch):
    """/tmp liegt im Arbeitsspeicher und fasst nur 2 GB (unraid/slipsnap.xml), Backups dürfen größer sein."""
    import tempfile

    admin.upload("private", title="Gross")
    d = admin.upload("private").json()["id"]
    for i in range(3):
        (settings.files_dir / d[:2] / d / f"9{i}.bin").write_bytes(b"x" * 1_000_000)
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "voll"))  # jede Datei in /tmp scheitert
    r = admin.client.post("/api/backup/restore", data={"passphrase": PASS},
                          files={"file": ("b.slipsnap", blob, "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert len(list(settings.files_dir.rglob("9?.bin"))) == 3 and not _leftovers(settings)


def test_restore_upload_errors_leave_nothing_behind(app, admin, settings, monkeypatch):
    from app import routes_backup

    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = b"x" * 3_000_000  # größer als alles, was im Speicher zwischengehalten wird
    post = lambda body, headers: admin.client.post("/api/backup/restore", content=body, headers=headers)  # noqa: E731

    body, headers = _multipart(blob, passphrase=PASS)
    assert post(body, headers).json()["detail"] == "Keine SlipSnap-Backup-Datei"
    assert post(body[:2_000_000], headers).status_code == 400  # Formular ohne Ende
    assert post(b"kein Formular", headers).status_code == 400
    assert post(body, {"Content-Type": "multipart/form-data"}).status_code == 400
    r = post(_multipart(blob)[0], headers)
    assert r.status_code == 400 and "Passphrase" in r.json()["detail"]
    r = post(body.replace(b'; filename="b.slipsnap"', b""), headers)  # Feld statt Datei: höchstens 1 MB
    assert r.status_code == 400
    r = post(_multipart(b"", passphrase=PASS)[0].replace(b'name="file"; filename="b.slipsnap"', b'name="x"'), headers)
    assert r.status_code == 400 and "Backup-Datei wählen" in r.json()["detail"]
    r = post(_multipart(blob, **{f"f{i}": "x" for i in range(9)})[0], headers)
    assert r.status_code == 400
    two = body.replace(b"--grenze123--\r\n", b"") + body
    assert post(two, headers).status_code == 400  # nur eine Datei
    assert not _leftovers(settings)

    # Größenlimit auch ohne Angabe der Länge
    monkeypatch.setattr(backup, "MAX_RESTORE_UPLOAD", 1_500_000)
    assert post((body[i:i + 100_000] for i in range(0, len(body), 100_000)), headers).status_code == 413
    assert not _leftovers(settings)
    monkeypatch.undo()

    # Zu wenig Platz: vor dem langen Hochladen sagen
    _disk(monkeypatch, lambda: len(body))
    r = post(body, headers)
    assert r.status_code == 507 and "Zu wenig Speicherplatz" in r.json()["detail"]
    monkeypatch.undo()

    # Verbindung bricht mitten im Hochladen ab: die halbe Datei ist sofort weg
    from starlette.requests import ClientDisconnect

    async def broken(stream, cap):
        yield body[:2_500_000]
        assert _leftovers(settings)
        raise ClientDisconnect
    monkeypatch.setattr(routes_backup, "_limited", broken)
    with pytest.raises(ClientDisconnect):
        post(body, headers)
    assert not _leftovers(settings)


def test_restore_upload_checks_permission_before_reading(family, settings, monkeypatch):
    from app import routes_backup

    def never(*a):
        raise AssertionError("Upload ohne Berechtigung angenommen")
    monkeypatch.setattr(routes_backup, "_limited", never)
    admin, anna = family
    body, headers = _multipart(b"x" * 10, passphrase=PASS)
    assert anna.client.post("/api/backup/restore", content=body, headers=headers).status_code == 403
    from conftest import new_client
    assert new_client(admin.client.app).post("/api/backup/restore", content=body, headers=headers).status_code == 401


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


def _archive(blob, extra):
    """Backup entpacken, Einträge anhängen und mit derselben Passphrase neu verschlüsseln."""
    src = io.BytesIO(blob)
    salt, t, m, p, header = backup_crypto.read_header(src)
    key = backup_crypto.derive_key(PASS, salt, t, m, p)
    plain = io.BufferedReader(backup_crypto.DecryptingReader(src, key, header)).read()
    out = io.BytesIO()
    enc = backup_crypto.EncryptingWriter(out, key, salt, t, m, p)
    with tarfile.open(fileobj=io.BytesIO(plain)) as old, tarfile.open(fileobj=enc, mode="w|") as new:
        for member in old:
            new.addfile(member, old.extractfile(member))
        for info, data in extra:
            info.size = len(data)
            new.addfile(info, io.BytesIO(data))
    enc.close()
    return out.getvalue()


def test_restore_ignores_other_files_in_the_database_folder(app, admin):
    """apply() leitet den Zielnamen ab: „db/AAAAAAAAAAA“ überschrieb früher die schon geprüfte Datenbank."""
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = _archive(admin.client.get("/api/backup/download").content,
                    [(tarfile.TarInfo(f"db/{n}"), b"kaputt" * 999) for n in ("AAAAAAAAAAA", "zzzzzzzzzzz/x", "slipsnap.db-shm")])
    r = admin.client.post("/api/backup/restore", data={"passphrase": PASS}, files={"file": ("b.slipsnap", blob)})
    assert r.status_code == 200, r.text
    assert admin.client.get("/api/status").status_code == 200 and admin.login().status_code == 200


def test_skipped_entries_count_towards_the_limit(admin, monkeypatch, tmp_path):
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    big = _archive(blob, [(tarfile.TarInfo("sonstwas"), bytes(3_000_000))])
    many = _archive(blob, [(tarfile.TarInfo(f"files/{n}"), b"") for n in range(50)])
    for data in (big, many):
        assert backup.extract(io.BytesIO(data), PASS, tmp_path / "staging")
    monkeypatch.setattr(backup, "MAX_RESTORE_TOTAL", 3_000_000)
    monkeypatch.setattr(backup, "MAX_ENTRIES", 40)
    for data in (big, many):
        with pytest.raises(backup_crypto.BackupError, match="zu groß"):
            backup.extract(io.BytesIO(data), PASS, tmp_path / "staging")


def test_settings_are_not_lost_when_two_threads_save(app):
    import threading

    store = app.state.ctx.settings_store
    threads = [threading.Thread(target=lambda n=n: [store.update("t", **{f"{n}-{i}": 1}) for i in range(15)]) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(store.get("t")) == 60


def test_disconnecting_during_a_token_refresh_stays_disconnected(app):
    from app.cloud import CloudError, OneDrive

    store = app.state.ctx.settings_store

    def answer(request):
        OneDrive(store).disconnect()
        return httpx.Response(200, json={"access_token": "neu", "refresh_token": "neu", "expires_in": 3600})

    prov = OneDrive(store, httpx.MockTransport(answer))
    prov.save(client_id="id", refresh_token="alt")
    with pytest.raises(CloudError, match="nicht verbunden"):
        prov.access_token()
    assert prov.config() == {"client_id": "id"}


def _restore(person, blob):
    return person.client.post("/api/backup/restore", data={"passphrase": PASS},
                              files={"file": ("b.slipsnap", blob, "application/octet-stream")})


@pytest.mark.parametrize("sql, text", [
    ("DELETE FROM schema_version WHERE version > 11", "konnte nicht gelesen"),  # Migration 13 trifft auf ihre eigene Tabelle
    ("INSERT INTO schema_version(version) VALUES (9999)", "neueren Version")])
def test_restore_of_a_database_that_cannot_be_migrated(app, admin, settings, sql, text):
    """Das fällt vor dem Ersetzen auf: danach startete der Server nicht mehr."""
    admin.upload("shared", title="Bleibt")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    c = app.state.ctx
    with c.db.connect() as conn:
        good = [r[0] for r in conn.execute("SELECT version FROM schema_version")]
        conn.execute(sql)
    blob = admin.client.get("/api/backup/download").content
    with c.db.transaction() as conn:
        conn.execute("DELETE FROM schema_version")
        conn.executemany("INSERT INTO schema_version(version) VALUES (?)", [(v,) for v in good])
    r = _restore(admin, blob)
    assert r.status_code == 400 and text in r.json()["detail"], r.text
    assert app.state.ctx is c and not c.db.retired
    assert [d["meta"]["title"] for d in admin.client.get("/api/docs").json()["documents"]] == ["Bleibt"]
    assert not (settings.data_dir / ".restore-staging").exists()


def test_nothing_from_before_the_restore_is_written_afterwards(app, admin):
    """Was beim Einspielen noch läuft (E-Mail-Abruf, Virenscan, offene Anfragen), hat noch den bisherigen Stand."""
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    old = app.state.ctx
    old.settings_store.set("probe", "Backup")
    blob = admin.client.get("/api/backup/download").content
    old.settings_store.set("probe", "danach")
    assert _restore(admin, blob).status_code == 200
    with pytest.raises(sqlcipher3.OperationalError):
        old.settings_store.set("probe", "alter Stand")
    assert app.state.ctx.settings_store.get("probe") == "Backup"


def test_restore_waits_for_changes_in_progress(app, admin, monkeypatch):
    """Ein Beleg wird gerade „nur für mich“ und bekommt neue Dateien: Danach fehlten sonst die eingespielten."""
    doc = admin.upload("shared").json()["id"]
    c = app.state.ctx
    c.ocr.wait(100)
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    real, there, go = routes_docs._reencrypt_files, threading.Event(), threading.Event()

    def slow(*args):
        there.set()
        assert go.wait(30)
        return real(*args)
    monkeypatch.setattr(routes_docs, "_reencrypt_files", slow)
    other = new_client(app)
    other.cookies = admin.client.cookies
    answers = {}
    patch = threading.Thread(target=lambda: answers.update(
        patch=other.patch(f"/api/docs/{doc}", json={"visibility": "private"}).status_code))
    restore = threading.Thread(target=lambda: answers.update(restore=_restore(admin, blob).status_code))
    patch.start()
    assert there.wait(10)
    restore.start()
    time.sleep(2)
    assert restore.is_alive() and app.state.ctx is c
    go.set()
    patch.join(30)
    restore.join(60)
    assert answers == {"patch": 200, "restore": 200} and app.state.ctx is not c
    with pytest.raises(OSError):
        c.files.delete_document(doc)  # der alte Stand löscht keine eingespielten Dateien mehr
    assert admin.login().status_code == 200
    assert admin.client.get(f"/api/docs/{doc}").json()["visibility"] == "shared"
    assert admin.client.get(f"/api/docs/{doc}/pages/1").status_code == 200


def test_restore_ends_a_running_zip_export(app, admin):
    """Nach dem Einspielen müssen sich alle neu anmelden: Dann bekommt auch ein offener Export keine Belege mehr."""
    for _ in range(3):
        admin.upload("private")
    c = app.state.ctx
    c.ocr.wait(100)
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    blob = admin.client.get("/api/backup/download").content
    session = c.sessions.get(admin.client.cookies.get(COOKIE))
    user = CurrentUser(1, "rene", "Rene", True, session.user_key, session)
    with c.db.connect() as conn:
        docs = [d for *_, d in routes_docs._visible(c, user, conn)]
    export = routes_docs._zip(c, user, docs, "de")
    data = next(export)
    assert _restore(admin, blob).status_code == 200
    names = zipfile.ZipFile(io.BytesIO(data + b"".join(export))).namelist()
    assert sum(n.endswith(".pdf") for n in names) <= 1 and any("UNVOLLSTÄNDIG" in n for n in names), names
