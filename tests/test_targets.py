"""Backup-Ziele im Heimnetz (Ordner/NFS, SFTP, SMB), Zeitplan und Aufbewahrung."""
from __future__ import annotations

import io
import os
import shutil
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlcipher3

from app import backup, backup_crypto, cloud, targets
from app.backup_service import BackupService
from app.cloud import CloudError
from smbprotocol.exceptions import SMBOSError
from smbprotocol.header import NtStatus

PASS = "korrekt pferd batterie heftklammer"


def _setup(admin, **_):
    assert admin.client.post("/api/backup/passphrase", json={"passphrase": PASS}).status_code == 200


def test_is_due_daily_weekly_monthly():
    due = BackupService.is_due
    d = {"enabled": True, "freq": "daily", "hour": 3}
    assert due(d, datetime(2026, 12, 16, 3, 0), None)
    assert not due(d, datetime(2026, 12, 16, 4, 0), None)
    assert not due(d, datetime(2026, 12, 16, 3, 30), "2026-12-16")
    assert not due({**d, "enabled": False}, datetime(2026, 12, 16, 3, 0), None)
    w = {"enabled": True, "freq": "weekly", "weekday": 2, "hour": 3}  # Mittwoch
    assert due(w, datetime(2026, 12, 16, 3, 0), None)  # 16.12.2026 ist ein Mittwoch
    assert not due(w, datetime(2026, 12, 17, 3, 0), None)
    m = {"enabled": True, "freq": "monthly", "day": 1, "hour": 22}
    assert due(m, datetime(2027, 1, 1, 22, 5), None)
    assert not due(m, datetime(2027, 1, 2, 22, 5), None)


def _scheduled(admin, c, tmp_path, since, **sched):
    """Ordner-Ziel mit Zeitplan, eingeschaltet zum Zeitpunkt ``since``. Gibt den Ordner zurück."""
    _setup(admin)
    share = tmp_path / "share"
    share.mkdir()
    c.backup.provider("folder").configure({"path": str(share)})
    c.backup.set_schedule("folder", {"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 3, "keep": 50,
                                     **sched}, now=since)
    return share


def test_missed_slots_are_caught_up(app, admin, tmp_path):
    c = app.state.ctx
    share = _scheduled(admin, c, tmp_path, datetime(2027, 1, 20, 12, 0), freq="monthly")
    tick = c.backup.tick
    ok = lambda: c.backup.provider("folder").config()["last"]["ok"]  # noqa: E731
    assert not tick(datetime(2027, 1, 20, 12, 1))  # gerade eingeschaltet: nichts Altes nachholen
    assert tick(datetime(2027, 2, 1, 4, 10)) and ok()  # um 03:00 war der Server aus
    assert not tick(datetime(2027, 2, 1, 5, 0)) and not tick(datetime(2027, 2, 28, 23, 0))
    share.rename(tmp_path / "weg")
    assert tick(datetime(2027, 3, 1, 3, 0)) and not ok()
    assert not tick(datetime(2027, 3, 1, 3, 30))
    (tmp_path / "weg").rename(share)
    before = sorted(c.backup.local_dir().iterdir())
    assert tick(datetime(2027, 3, 1, 4, 0)) and ok()
    assert sorted(c.backup.local_dir().iterdir()) == before  # dasselbe Backup noch einmal übertragen
    assert not tick(datetime(2027, 3, 31, 23, 0))
    # Zeitplan geändert: zählt ab jetzt; nur „Behalten“ geändert: kein Neubeginn
    sched = c.backup.schedule_for("folder")
    c.backup.set_schedule("folder", {**sched, "freq": "daily", "hour": 1}, now=datetime(2027, 4, 5, 12, 0))
    assert not tick(datetime(2027, 4, 5, 12, 1)) and tick(datetime(2027, 4, 6, 1, 0))
    c.backup.set_schedule("folder", {**sched, "freq": "daily", "hour": 1, "keep": 9}, now=datetime(2027, 4, 6, 1, 30))
    assert not tick(datetime(2027, 4, 6, 1, 31))


def test_failing_backup_is_retried_but_not_forever(app, admin, tmp_path):
    c = app.state.ctx
    _scheduled(admin, c, tmp_path, datetime(2027, 1, 5, 1, 0)).rmdir()
    assert [h for h in range(3, 24) if c.backup.tick(datetime(2027, 1, 5, h, 1))] == [3, 4, 5, 6]
    assert c.backup.tick(datetime(2027, 1, 6, 3, 1))  # neuer Termin
    # Seltene Zeitpläne: nach den ersten Versuchen einmal täglich weiter, sonst fehlt gleich ein ganzer Monat
    c.backup.set_schedule("folder", {**c.backup.schedule_for("folder"), "freq": "monthly"}, now=datetime(2027, 1, 20))
    tries = [(d, h) for d in range(1, 29) for h in range(24) if c.backup.tick(datetime(2027, 2, d, h, 1))]
    assert tries == [(1, 3), (1, 4), (1, 5), (1, 6)] + [(d, 6) for d in range(2, 8)]


def test_killed_backup_is_repeated(app, admin, tmp_path, monkeypatch):
    """Container-Update mitten im Lauf: der Termin gilt erst nach einem fertigen Backup als erledigt."""
    c = app.state.ctx
    share = _scheduled(admin, c, tmp_path, datetime(2027, 1, 5, 1, 0), hour=6)
    real = backup.create_backup

    def killed(*a):
        raise SystemExit
    monkeypatch.setattr(backup, "create_backup", killed)
    with pytest.raises(SystemExit):
        c.backup.tick(datetime(2027, 1, 5, 6, 0))
    monkeypatch.setattr(backup, "create_backup", real)
    again = BackupService(c)
    assert not again.tick(datetime(2027, 1, 5, 6, 5))
    assert again.tick(datetime(2027, 1, 5, 7, 0)) and len(list(share.iterdir())) == 1
    assert not again.tick(datetime(2027, 1, 5, 8, 0))


def test_schedule_and_clock_changes():
    due = BackupService.is_due
    d = {"enabled": True, "freq": "daily", "hour": 2}
    assert due(d, datetime(2027, 3, 28, 3, 0), "2027-03-27")  # Sommerzeit: 02:00 gibt es an diesem Tag nicht
    assert due(d, datetime(2027, 10, 31, 2, 0), "2027-10-30")
    assert not due(d, datetime(2027, 10, 31, 2, 0), "2027-10-31")  # Winterzeit: 02:00 kommt zweimal
    w = {"enabled": True, "freq": "weekly", "weekday": 6, "hour": 2}
    assert not due(w, datetime(2027, 3, 28, 1, 59), "2027-03-21") and due(w, datetime(2027, 3, 29, 0, 0), "2027-03-21")
    # Uhr ging kurz falsch: ein „erledigter“ Termin in der Zukunft darf Backups nicht jahrelang aussetzen
    assert due(d, datetime(2027, 1, 5, 2, 0), "2035-01-01") and not due(d, datetime(2027, 1, 5, 9, 0), "2035-01-01")


def test_folder_target_roundtrip_schedule_and_retention(app, admin, tmp_path, monkeypatch):
    c = app.state.ctx
    cl = admin.client
    _setup(admin)
    dest = tmp_path / "nfs"
    dest.mkdir()

    # Validierung
    for bad in ("relativ", "/data", "/etc/x", str(tmp_path / "fehlt")):
        r = cl.post("/api/backup/targets/folder/settings", json={"path": bad})
        assert r.status_code == 400, (bad, r.text)
    r = cl.post("/api/backup/targets/folder/settings", json={"path": str(dest)})
    assert r.status_code == 200, r.text
    r = cl.post("/api/backup/targets/folder/test")
    assert r.status_code == 200 and r.json()["where"] == str(dest)
    assert list(dest.iterdir()) == []  # Testdatei wieder gelöscht

    st = cl.get("/api/backup/status").json()
    t = st["targets"]["folder"]
    assert t["kind"] == "lan" and t["connected"] and t["fields"][0]["name"] == "path"
    assert t["schedule"]["enabled"] is False

    # Zeitplan: wöchentlich, 2 behalten
    sched = {"enabled": True, "freq": "weekly", "weekday": 2, "day": 1, "hour": 3, "keep": 2}
    assert cl.post("/api/backup/targets/folder/schedule", json=sched).status_code == 200
    assert cl.post("/api/backup/targets/folder/schedule", json={**sched, "freq": "stündlich"}).status_code == 422
    assert cl.post("/api/backup/targets/nix/schedule", json=sched).status_code == 404

    admin.upload("private", title="Ordnerbeleg")
    names = [f"SlipSnap-Backup-2026-12-{day}_030100.slipsnap" for day in (16, 23, 30)]
    made = iter(names)
    monkeypatch.setattr(backup, "backup_name", lambda now=None: next(made))
    for day in (16, 23, 30):  # drei Mittwoche
        assert c.backup.tick(datetime(2026, 12, day, 3, 1))
        assert not c.backup.tick(datetime(2026, 12, day, 3, 40))  # nur einmal am Tag
    assert not c.backup.tick(datetime(2026, 12, 17, 3, 1))  # Donnerstag
    files = sorted(p.name for p in dest.iterdir())
    assert files == names[1:]  # Aufbewahrung: 2, nichts Halbes bleibt liegen
    data = (dest / files[-1]).read_bytes()
    assert data.startswith(backup_crypto.MAGIC) and b"Ordnerbeleg" not in data

    listed = cl.get("/api/backup/targets/folder/files").json()["files"]
    assert {f["name"] for f in listed} == set(files)
    r = cl.post("/api/backup/targets/folder/restore", json={"file_id": "../../etc/passwd", "passphrase": PASS})
    assert r.status_code == 502 and "Ungültiger Dateiname" in r.text
    r = cl.post("/api/backup/targets/folder/restore", json={"file_id": files[-1], "passphrase": PASS})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("link", ["part", "final", "tmp"])
def test_folder_target_does_not_write_through_links(app, tmp_path, link):
    """Ein auf der Freigabe vorbereiteter Link darf nie auf Datenbank oder Schlüssel des Servers umleiten."""
    dest, victim = tmp_path / "nfs", tmp_path / "master.key"
    dest.mkdir()
    victim.write_bytes(b"original")
    prov = targets.FolderTarget(app.state.ctx.settings_store)
    prov.save(path=str(dest))
    src = tmp_path / "SlipSnap-Backup-2026-12-16_030000.slipsnap"
    src.write_bytes(b"backup")
    if link == "tmp":  # Testdatei: selbst ein erratener Name wird nicht überschrieben
        name = "SlipSnap-Backup-test-00000000.tmp"
        (dest / name).symlink_to(victim)
        with pytest.raises(OSError):
            prov._put_bytes(name, b"x")
    else:
        (dest / (src.name + (".part" if link == "part" else ""))).symlink_to(victim)
        prov.upload(src)
        assert (dest / src.name).read_bytes() == b"backup" and not (dest / src.name).is_symlink()
    assert victim.read_bytes() == b"original"


def test_folder_target_cleans_up_own_part_files(app, tmp_path, monkeypatch):
    dest = tmp_path / "nfs"
    dest.mkdir()
    prov = targets.FolderTarget(app.state.ctx.settings_store)
    prov.save(path=str(dest))
    src = tmp_path / "SlipSnap-Backup-2026-12-16_030000.slipsnap"
    src.write_bytes(b"backup")
    # Fehler beim Schreiben: nichts bleibt liegen
    monkeypatch.setattr(targets.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("voll")))
    with pytest.raises(CloudError):
        prov.upload(src)
    assert list(dest.iterdir()) == []
    monkeypatch.undo()
    # Alte Reste abgebrochener Läufe (Container beendet) verschwinden, laufende Übertragungen und Fremdes nicht
    running = "SlipSnap-Backup-2026-12-17_030000.slipsnap.0a1b2c3d.part"
    old = ("SlipSnap-Backup-2026-12-15_030000.slipsnap.0a1b2c3d.part", "SlipSnap-Backup-2026-12-14_030000.slipsnap.part",
           "film.part")
    for name in (running, *old):
        (dest / name).write_bytes(b"halb")
    for name in old:
        os.utime(dest / name, (0, 0))
    prov.upload(src)
    assert {p.name for p in dest.iterdir()} == {src.name, running, "film.part"}


def test_settings_keep_password_and_hide_it(app, admin, monkeypatch):
    cl = admin.client
    r = cl.post("/api/backup/targets/smb/settings",
                json={"server": "nas", "share": "backups", "username": "rene", "password": "geheim123"})
    assert r.status_code == 200, r.text
    st = cl.get("/api/backup/status").json()["targets"]["smb"]
    assert "geheim123" not in str(st) and st["secrets_set"]["password"] is True
    assert st["account"] == "\\\\nas\\backups"
    # leeres Passwort = unverändert
    r = cl.post("/api/backup/targets/smb/settings",
                json={"server": "nas", "share": "backups", "path": "slip/snap", "username": "rene", "password": ""})
    assert r.status_code == 200
    prov = app.state.ctx.backup.provider("smb")
    assert prov.config()["password"] == "geheim123"
    assert prov.describe() == "\\\\nas\\backups\\slip\\snap"
    # Pflichtfeld fehlt
    r = cl.post("/api/backup/targets/smb/settings", json={"server": "", "share": "b", "username": "u"})
    assert r.status_code == 400
    # Cloud-Ziele nehmen keine LAN-Einstellungen
    assert cl.post("/api/backup/targets/gdrive/settings", json={"x": "y"}).status_code == 400
    assert cl.post("/api/backup/targets/smb/config", json={"client_id": "a" * 20, "client_secret": "b" * 20}).status_code == 400


def test_targets_need_admin(family):
    _, anna = family
    assert anna.client.post("/api/backup/targets/folder/settings", json={"path": "/tmp"}).status_code == 403
    assert anna.client.post("/api/backup/targets/folder/test").status_code == 403
    assert anna.client.post("/api/backup/targets/folder/schedule",
                            json={"enabled": True, "hour": 3, "keep": 3}).status_code == 403


# ----------------------------------------------------------------- SFTP/SMB mit Attrappen
class _Attr:
    def __init__(self, p: Path):
        self.filename = p.name
        self.st_size = p.stat().st_size


class _RemoteFile(io.FileIO):
    def stat(self):
        return SimpleNamespace(st_size=os.fstat(self.fileno()).st_size)

    def prefetch(self, size, max_concurrent_requests):
        pass


class FakeSftp:
    """Verhält sich wie paramiko.SFTPClient, schreibt aber in einen lokalen Ordner."""

    def __init__(self, root: Path):
        self.root = root

    def _p(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def listdir_iter(self, path, read_aheads=50):
        return iter([_Attr(p) for p in self._p(path).iterdir()])

    def putfo(self, fo, path, confirm=True):
        self._p(path).write_bytes(fo.read())

    def put(self, local, path, confirm=True):
        shutil.copyfile(local, self._p(path))

    def posix_rename(self, a, b):
        os.replace(self._p(a), self._p(b))

    def open(self, path, mode):
        return _RemoteFile(self._p(path), mode)

    def remove(self, path):
        p = self._p(path)
        if not p.exists():
            raise FileNotFoundError(path)
        p.unlink()

    def close(self):
        pass


class _Closer:
    def close(self):
        pass


def test_sftp_target_with_fake_server(app, admin, tmp_path, monkeypatch):
    root = tmp_path / "sftp"
    (root / "backups").mkdir(parents=True)
    monkeypatch.setattr(targets.SftpTarget, "_connect", lambda self: (_Closer(), FakeSftp(root)))
    cl = admin.client
    _setup(admin)
    r = cl.post("/api/backup/targets/sftp/settings",
                json={"host": "nas", "port": "22", "username": "rene", "path": "/backups"})
    assert r.status_code == 400 and "Passwort" in r.json()["detail"]
    r = cl.post("/api/backup/targets/sftp/settings",
                json={"host": "nas", "port": "x", "username": "rene", "password": "pw", "path": "/backups"})
    assert r.status_code == 400
    r = cl.post("/api/backup/targets/sftp/settings",
                json={"host": "nas", "port": "2222", "username": "rene", "password": "pw", "path": "/backups/"})
    assert r.status_code == 200, r.text
    assert cl.post("/api/backup/targets/sftp/test").json()["where"] == "rene@nas:/backups/"
    r = cl.post("/api/backup/targets/sftp/settings",
                json={"host": "nas", "username": "rene", "private_key": "kein schlüssel", "path": "/b"})
    assert r.status_code == 400 and "Schlüssel" in r.json()["detail"]

    res = app.state.ctx.backup.run(["sftp"])
    assert res["ok"], res
    files = [p.name for p in (root / "backups").iterdir()]
    assert len(files) == 1 and files[0].endswith(".slipsnap")
    listed = cl.get("/api/backup/targets/sftp/files").json()["files"]
    r = cl.post("/api/backup/targets/sftp/restore", json={"file_id": listed[0]["id"], "passphrase": PASS})
    assert r.status_code == 200, r.text


def test_sftp_host_key_change_resets_on_new_host(app):
    prov = app.state.ctx.backup.provider("sftp")
    prov.store.set(prov.key, {"host": "a", "username": "u", "password": "p", "path": "/b", "host_key": "SHA256:x"})
    prov.configure({"host": "a", "username": "u", "path": "/b"})
    assert prov.config()["host_key"] == "SHA256:x"  # gleicher Server: gemerkter Schlüssel bleibt
    prov.configure({"host": "b", "username": "u", "password": "p", "path": "/b"})
    assert "host_key" not in prov.config()  # neuer Server: neu lernen


def test_sftp_private_key_is_secret(app, admin):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    pem = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
    cl = admin.client
    body = {"host": "nas", "username": "rene", "private_key": pem, "path": "/b"}
    assert cl.post("/api/backup/targets/sftp/settings", json=body).status_code == 200
    st = cl.get("/api/backup/status").json()["targets"]["sftp"]
    key_body = pem.splitlines()[1]
    assert key_body not in str(st) and "private_key" not in st["settings"]
    assert st["secrets_set"]["private_key"] is True
    # leer lassen = unverändert
    r = cl.post("/api/backup/targets/sftp/settings", json={**body, "private_key": "  ", "path": "/c"})
    assert r.status_code == 200, r.text
    cfg = app.state.ctx.backup.provider("sftp").config()
    assert cfg["private_key"].strip() == pem.strip() and cfg["path"] == "/c"


class FakeSmb:
    """Verhält sich wie das Modul smbclient für UNC-Pfade \\\\server\\share\\..."""

    def __init__(self, root: Path):
        self.root = root

    def _p(self, unc: str) -> Path:
        parts = unc.lstrip("\\").split("\\")[2:]  # Server und Freigabe weglassen
        return self.root.joinpath(*parts)

    def scandir(self, unc):
        return os.scandir(self._p(unc))

    def open_file(self, unc, mode="rb"):
        return open(self._p(unc), mode)

    def remove(self, unc):
        p = self._p(unc)
        if not p.exists():
            # wie smbprotocol: SMBOSError ist ein OSError mit errno 2, aber kein FileNotFoundError
            raise SMBOSError(NtStatus.STATUS_OBJECT_NAME_NOT_FOUND, unc)
        os.remove(p)

    def replace(self, a, b):
        os.replace(self._p(a), self._p(b))


def test_smb_target_with_fake_server(app, admin, tmp_path, monkeypatch):
    root = tmp_path / "smb"
    (root / "slipsnap").mkdir(parents=True)
    monkeypatch.setattr(targets.SmbTarget, "_session", lambda self: FakeSmb(root))
    cl = admin.client
    _setup(admin)
    r = cl.post("/api/backup/targets/smb/settings",
                json={"server": "nas", "share": "backups", "path": "slipsnap", "username": "rene", "password": "pw"})
    assert r.status_code == 200, r.text
    assert cl.post("/api/backup/targets/smb/test").status_code == 200
    cl.post("/api/backup/targets/smb/schedule",
            json={"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 3, "keep": 1})
    c = app.state.ctx
    for i in range(2):
        assert c.backup.run(["smb"])["ok"]
        for f in (root / "slipsnap").iterdir():
            if not f.name.startswith("SlipSnap-Backup-2020-"):
                f.rename(f.with_name(f"SlipSnap-Backup-2020-01-0{i + 1}_030000.slipsnap"))
    res = c.backup.run(["smb"])
    assert [f.name for f in (root / "slipsnap").iterdir()] == [res["file"]]  # Aufbewahrung 1: nur das neue


def test_new_backup_survives_one_from_the_future(app, admin, tmp_path, monkeypatch):
    """Die Uhr ging einmal vor: Nach Namen sortiert ist jedes neue Backup „älter“, gelöscht werden darf es trotzdem nicht."""
    c, cl = app.state.ctx, admin.client
    share = tmp_path / "share"
    share.mkdir()
    _setup(admin)
    cl.post("/api/backup/targets/folder/settings", json={"path": str(share)})
    for pid in ("folder", "server"):
        cl.post(f"/api/backup/targets/{pid}/schedule", json={"enabled": True, "hour": 3, "keep": 1})
    names = [f"SlipSnap-Backup-{day}_030000.slipsnap" for day in ("2030-01-01", "2026-03-01", "2026-03-02", "2026-03-03")]
    made = iter(names)
    monkeypatch.setattr(backup, "backup_name", lambda now=None: next(made))
    for n in range(3):
        res = c.backup.run(["folder"])
        assert res["ok"] and res["targets"]["folder"]["removed"] == (n == 2)
        for folder in (share, c.backup.local_dir()):
            assert {f.name for f in folder.iterdir()} == {names[0], names[n]}

    # Auch wenn der Platz knapp ist, bleibt vor dem nächsten Backup das jüngste echte liegen
    free = lambda _: SimpleNamespace(free=backup._space_needed(c.settings) - 1)  # noqa: E731
    monkeypatch.setattr(backup.shutil, "disk_usage", free)
    assert "Zu wenig Speicherplatz" in c.backup.run(["folder"])["error"]
    assert {f.name for f in c.backup.local_dir().iterdir()} == {names[0], names[2]}


def test_database_error_at_the_end_does_not_block_further_backups(app, admin, monkeypatch):
    c = app.state.ctx
    _setup(admin)

    def full(*_):
        raise sqlcipher3.OperationalError("disk I/O error")
    with monkeypatch.context() as m:
        m.setattr(backup, "create_backup", full)
        m.setattr(backup, "backup_config", full)
        with pytest.raises(sqlcipher3.OperationalError):
            c.backup.run([])
    assert not c.backup.running and not c.backup.lock.locked()
    assert c.backup.run([])["ok"]


def test_partial_copies_are_removed_from_targets(app, admin, tmp_path, monkeypatch):
    """Halbe Übertragungen (Verbindung weg, Container mittendrin beendet) bleiben nicht auf dem Ziel liegen."""
    share = tmp_path / "share"
    share.mkdir()
    _setup(admin)
    admin.client.post("/api/backup/targets/folder/settings", json={"path": str(share)})
    (share / "SlipSnap-Backup-2026-01-04_030000.slipsnap.part").write_bytes(b"halb")
    (share / "fremd.part").write_bytes(b"x")
    assert app.state.ctx.backup.run(["folder"])["ok"]
    assert sorted(p.suffix for p in share.iterdir()) == [".part", ".slipsnap"] and (share / "fremd.part").exists()

    class Broken(FakeSftp):
        def put(self, local, path, confirm=True):
            self._p(path).write_bytes(b"halb")
            raise OSError("Verbindung weg")
    root = tmp_path / "sftp"
    (root / "b").mkdir(parents=True)
    monkeypatch.setattr(targets.SftpTarget, "_connect", lambda self: (_Closer(), Broken(root)))
    admin.client.post("/api/backup/targets/sftp/settings", json={"host": "nas", "username": "u", "password": "p", "path": "/b"})
    res = app.state.ctx.backup.run(["sftp"])
    assert "Verbindung weg" in res["targets"]["sftp"]["error"] and not list((root / "b").iterdir())


def test_failing_target_does_not_stop_others(app, admin, tmp_path, monkeypatch):
    def boom(self):
        raise CloudError("Server weg")
    monkeypatch.setattr(targets.SmbTarget, "_session", boom)
    dest = tmp_path / "ok"
    dest.mkdir()
    cl = admin.client
    _setup(admin)
    cl.post("/api/backup/targets/smb/settings", json={"server": "nas", "share": "b", "username": "u", "password": "p"})
    cl.post("/api/backup/targets/folder/settings", json={"path": str(dest)})
    res = app.state.ctx.backup.run()
    assert not res["ok"]
    assert res["targets"]["smb"]["error"] == "Server weg"
    assert res["targets"]["folder"]["ok"] and len(list(dest.iterdir())) == 1
    assert cl.post("/api/backup/run", json={"target": "nix"}).status_code == 404


def test_safe_name_rejects_paths():
    for bad in ("../x", "x.slipsnap", "/etc/passwd"):
        with pytest.raises(CloudError):
            targets.Target._safe_name(bad) if not bad.startswith("..") else targets.Target._safe_name("..")
    assert targets.Target._safe_name("a/b/SlipSnap-Backup-1.slipsnap") == "SlipSnap-Backup-1.slipsnap"


def test_legacy_global_schedule_still_works(app, admin):
    c = app.state.ctx
    _setup(admin)
    c.settings_store.update(backup.SETTINGS_KEY, schedule_enabled=True, schedule_hour=2, keep=4)
    assert c.backup.schedule_for("server")["enabled"]
    assert c.backup.schedule_for("onedrive")["keep"] == 4
    calls = []
    c.backup.run = lambda t=None: calls.append(t)
    assert c.backup.tick(datetime(2026, 12, 16, 2, 0))
    assert calls == [[]]  # nur das Backup auf dem Server


@pytest.mark.parametrize("limit", [("LIST_MAX", 50), ("LIST_TIME", -1)])
def test_endless_listing_does_not_hold_up_the_backups(limit, monkeypatch):
    import itertools

    from app import targets
    from app.cloud import CloudError
    monkeypatch.setattr(targets, *limit)
    taken = []
    with pytest.raises(CloudError, match="Zu viele Dateien"):
        for e in targets._bounded(itertools.count()):
            taken.append(e)
    assert len(taken) <= 50
    monkeypatch.undo()
    assert list(targets._bounded(iter("abc"))) == list("abc")


@pytest.fixture
def sftp_server():
    """SFTP-Server, dessen Antwort auf „Verzeichnis lesen“ der Test bestimmt: (Anzahl laut Kopf, Namen)."""
    import socket
    import threading

    import paramiko
    from paramiko import sftp

    class Login(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            return paramiko.AUTH_SUCCESSFUL

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED

    class Server(paramiko.SFTPServer):
        answer = (0, [])

        def _process(self, t, number, msg):
            if t == sftp.CMD_OPENDIR:
                return self._response(number, sftp.CMD_HANDLE, b"h")
            if t == sftp.CMD_CLOSE:
                return self._send_status(number, sftp.SFTP_OK)
            if t != sftp.CMD_READDIR:
                return super()._process(t, number, msg)
            count, names = self.answer
            m = paramiko.Message()
            m.add_int(number)
            m.add_int(count)
            for name in names:
                m.add_string(name)
                m.add_string(b"")
                m.add_int(0)
            self._send_packet(sftp.CMD_NAME, m)

    key = paramiko.ECDSAKey.generate()
    listen = socket.create_server(("127.0.0.1", 0))
    transports = []

    def serve():
        while True:
            try:
                t = paramiko.Transport(listen.accept()[0])
            except OSError:
                return
            t.add_server_key(key)
            t.set_subsystem_handler("sftp", Server, paramiko.SFTPServerInterface)
            transports.append(t)
            t.start_server(server=Login())

    threading.Thread(target=serve, daemon=True).start()
    yield Server, listen.getsockname()[1]
    listen.close()
    for t in transports:
        t.close()


@pytest.mark.parametrize("answer", [(0xFFFFFFFF, []), (500, [b"SlipSnap-Backup-x"] * 500), (500, [b"."] * 500)],
                         ids=["falsche Anzahl", "endlos", "endlos Punkt"])
def test_hostile_sftp_listing_does_not_stop_the_other_backups(app, admin, tmp_path, monkeypatch, sftp_server, answer):
    import time

    server, port = sftp_server
    server.answer = answer
    monkeypatch.setattr(targets, "LIST_TIME", 3)
    monkeypatch.setattr(targets, "LIST_MAX", 2000)
    prov = app.state.ctx.backup.provider("sftp")
    prov.store.set(prov.key, {"host": "127.0.0.1", "port": str(port), "username": "u", "password": "p", "path": "/b"})
    start = time.monotonic()
    with pytest.raises(CloudError):
        prov.prune(3)
    assert time.monotonic() - start < 15


def test_dripping_delete_does_not_stop_the_other_backups(app, admin, monkeypatch, sftp_server):
    import time

    from paramiko import sftp

    server, port = sftp_server
    server.answer = (6, [f"SlipSnap-Backup-2026-12-0{n}-020000.slipsnap".encode() for n in range(1, 7)])
    asked = []

    def process(self, t, number, msg):
        if t == sftp.CMD_REMOVE:  # kündigt 1 MB an und schickt jede Zehntelsekunde ein Byte
            asked.append(1)
            self.sock.send(b"\0\x10\0\0")
            for _ in range(200):
                self.sock.send(b"x")
                time.sleep(0.1)
        if t == sftp.CMD_READDIR:
            if process.listed:
                return self._send_status(number, sftp.SFTP_EOF)
            process.listed = True
        return original(self, t, number, msg)

    process.listed = False
    original = server._process
    monkeypatch.setattr(server, "_process", process)
    monkeypatch.setattr(targets, "LIST_TIME", 2)
    prov = app.state.ctx.backup.provider("sftp")
    prov.store.set(prov.key, {"host": "127.0.0.1", "port": str(port), "username": "u", "password": "p", "path": "/b"})
    start = time.monotonic()
    with pytest.raises(CloudError):
        prov.prune(3)
    assert asked == [1] and time.monotonic() - start < 10


def test_pruning_ends_after_a_while(app, monkeypatch):
    class Many(targets.Target):
        deleted = 0

        def _list_raw(self):
            return [{"id": n, "name": n} for n in (f"SlipSnap-Backup-2026-12-{d:02}-020000.slipsnap" for d in range(1, 21))]

        def delete(self, file_id):
            self.deleted += 1

    prov = object.__new__(Many)
    monkeypatch.setattr(targets, "LIST_TIME", -1)
    prov.prune(3)
    assert prov.deleted == 0
    monkeypatch.setattr(targets, "LIST_TIME", 60)
    prov.prune(3)
    assert prov.deleted == 17


def _sftp(app, port):
    prov = app.state.ctx.backup.provider("sftp")
    prov.store.set(prov.key, {"host": "127.0.0.1", "port": str(port), "username": "u", "password": "p", "path": "/b"})
    return prov


def test_sftp_server_silent_after_login_does_not_stop_the_other_backups(app, admin, monkeypatch, sftp_server):
    """Ein NAS, das die Anmeldung annimmt und dann verstummt, hielt früher alle Backups bis zum Neustart auf."""
    server, port = sftp_server
    monkeypatch.setattr(server, "start_subsystem", lambda self, *a: time.sleep(30))
    monkeypatch.setattr(targets, "CONNECT_TIME", 2)
    _setup(admin)
    _sftp(app, port)
    start = time.monotonic()
    res = app.state.ctx.backup.run(["sftp"])
    assert not res["ok"] and "file" in res and time.monotonic() - start < 20
    assert not app.state.ctx.backup.running


def test_smb_server_silent_after_login_is_cut_off(monkeypatch):
    """smbclient wartet ohne Zeitgrenze auf Antworten."""
    import uuid

    from smbclient import _pool
    from smbprotocol.connection import Connection
    from smbprotocol.transport import Tcp

    with socket.create_server(("127.0.0.1", 0)) as listen:  # nimmt an und antwortet nie
        conn = Connection(uuid.uuid4(), "127.0.0.1", listen.getsockname()[1])
        conn.transport = Tcp(*listen.getsockname(), 5)
        conn.transport.connect()
        conn._t_worker = threading.Thread(target=conn._process_message_thread, daemon=True)
        conn._t_worker.start()
        monkeypatch.setitem(_pool._SMB_CONNECTIONS, "nas:445", conn)
        prov = object.__new__(targets.SmbTarget)
        monkeypatch.setattr(prov, "_session", lambda: None)

        def wait(smb, alive):
            conn._t_worker.join(30)
            conn._check_worker_running()

        start = time.monotonic()
        with pytest.raises(CloudError, match="SMB"):
            prov._with(wait, limit=60, idle=1)
        assert time.monotonic() - start < 10


def test_watch_counts_from_the_last_sign_of_life():
    cuts = []
    with targets._watch(lambda: cuts.append(1), limit=60, idle=0.5) as alive:
        for _ in range(5):
            time.sleep(0.2)
            alive()
        assert not cuts
        time.sleep(1)
        assert cuts
    with targets._watch(lambda: cuts.append(2), limit=0.3, idle=60) as alive:
        for _ in range(5):
            time.sleep(0.1)
            alive()
        assert 2 in cuts


def test_backup_from_the_target_has_a_size_limit(app, tmp_path, monkeypatch):
    """Die Größe, die der Server nennt, legte früher mehrere GB Liste an, und das Schreiben hatte gar keine Grenze."""
    class Endless:
        def __init__(self, size):
            self.size, self.fetched = size, None

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def stat(self):
            return SimpleNamespace(st_size=self.size)

        def prefetch(self, size, max_concurrent_requests):
            self.fetched = size

        def read(self, n):
            return bytes(1000)

    monkeypatch.setattr(backup, "MAX_RESTORE_UPLOAD", 10_000)
    prov = app.state.ctx.backup.provider("sftp")
    prov.store.set(prov.key, {"host": "nas", "username": "u", "password": "p", "path": "/b"})
    name, dest = "SlipSnap-Backup-2026-12-01-020000.slipsnap", tmp_path / "ziel"
    for size in (2 ** 50, 10):
        f = Endless(size)
        monkeypatch.setattr(prov, "_connect", lambda: (_Closer(), SimpleNamespace(open=lambda *a: f, close=lambda: None)))
        with pytest.raises(CloudError, match="zu groß"):
            prov.download(name, dest)
        assert f.fetched == (None if size > 10_000 else 10)
    smb = app.state.ctx.backup.provider("smb")
    smb.store.set(smb.key, {"server": "nas", "share": "b", "username": "u", "password": "p"})
    monkeypatch.setattr(smb, "_session", lambda: SimpleNamespace(open_file=lambda *a, **k: Endless(0)))
    with pytest.raises(CloudError, match="zu groß"):
        smb.download(name, dest)
    assert dest.stat().st_size <= 10_000
    monkeypatch.undo()
    monkeypatch.setattr("app.cloud.shutil.disk_usage", lambda p: SimpleNamespace(free=1000))
    with pytest.raises(CloudError, match="Speicherplatz"):
        cloud.receive(iter([b"x"]), dest)


@pytest.mark.parametrize("pid, body, secret, host", [
    ("sftp", {"host": "nas", "username": "u", "path": "/b"}, "password", "host"),
    ("sftp", {"host": "nas", "username": "u", "path": "/b"}, "private_key", "host"),
    ("smb", {"server": "nas", "share": "b", "username": "u"}, "password", "server")])
def test_stored_secret_is_not_sent_to_another_server(app, admin, monkeypatch, pid, body, secret, host):
    monkeypatch.setattr(targets.SftpTarget, "validate", lambda self, cfg: None)  # kein echter Schlüssel nötig
    url, prov = f"/api/backup/targets/{pid}/settings", app.state.ctx.backup.provider(pid)
    assert admin.client.post(url, json={**body, secret: "geheim"}).status_code == 200
    r = admin.client.post(url, json={**body, host: "nas2"})
    assert r.status_code == 400 and "neu eingeben" in r.json()["detail"]
    assert prov.config()[host] == "nas" and prov.config()[secret].strip() == "geheim"
    assert admin.client.post(url, json={**body, "username": "v"}).status_code == 200
    assert prov.config()[secret].strip() == "geheim"
    assert admin.client.post(url, json={**body, host: "nas2", secret: "neu"}).status_code == 200
    assert (prov.config()[host], prov.config()[secret].strip()) == ("nas2", "neu")
