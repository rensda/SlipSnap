"""Backups bemerken fehlende und beschädigte Belegdateien und heben die letzte heile Kopie auf."""
from __future__ import annotations

import json
import os
from itertools import count
from types import SimpleNamespace

import pytest

from app import backup

PASS = "korrekt-pferd-batterie"


@pytest.fixture
def names(monkeypatch):
    """Jedes Backup bekommt einen eigenen Tag im Dateinamen (sonst nur sekundengenau)."""
    n = count(1)
    monkeypatch.setattr(backup, "backup_name", lambda now=None: f"SlipSnap-Backup-2026-03-{next(n):02d}_030000.slipsnap")


def _setup(app, admin, tmp_path, keep=2):
    c = app.state.ctx
    share = tmp_path / "share"
    share.mkdir()
    cl = admin.client
    cl.post("/api/backup/passphrase", json={"passphrase": PASS})
    cl.post("/api/backup/targets/folder/settings", json={"path": str(share)})
    for pid in ("folder", "server"):
        r = cl.post(f"/api/backup/targets/{pid}/schedule", json={"enabled": True, "hour": 3, "keep": keep})
        assert r.status_code == 200, r.text
    return c, share


def _page(c, doc_id):
    return c.settings.files_dir / doc_id[:2] / doc_id / "1.bin"


def _flip(path, mtime=True):
    """Ein Bit kippt auf der Platte: Inhalt anders, Änderungszeit gleich."""
    st, data = path.stat(), bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)
    if mtime:
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def _days(folder):
    return [int(f.name[24:26]) for f in sorted(folder.glob("*.slipsnap"))]


def test_damaged_receipts_are_named_and_the_last_good_copy_is_kept(app, family, tmp_path, names, caplog):
    admin, anna = family
    c, share = _setup(app, admin, tmp_path)
    shared = admin.upload("shared", title="Kaffeemaschine").json()["id"]
    private = anna.upload("private", title="Geheimes Geschenk").json()["id"]
    admin.upload("shared", title="Unversehrt")
    c.ocr.wait(60)  # erst dann ist das Foto fertig: Der Hintergrundauftrag schreibt die Datei sonst mitten im Test neu
    assert c.backup.run(["folder"])["ok"] and c.backup.run(["folder"])["ok"]
    original = _page(c, shared).read_bytes()

    _flip(_page(c, shared))
    _page(c, private).unlink()
    res = c.backup.run(["folder"])
    assert not res["ok"] and "2 Belege fehlen oder sind beschädigt" in res["error"]
    assert res["targets"]["folder"]["ok"]  # übertragen wurde es trotzdem
    st = admin.client.get("/api/backup/status").json()
    assert "„Kaffeemaschine“" in st["last_run"]["error"] and "1 privates Dokument von Anna" in st["last_run"]["error"]
    everything = json.dumps(st, ensure_ascii=False) + caplog.text + json.dumps(backup.backup_config(c), ensure_ascii=False)
    assert "Geschenk" not in everything and "Unversehrt" not in everything
    assert "Kaffeemaschine" not in caplog.text and "Kaffeemaschine" not in json.dumps(backup.backup_config(c))

    # Weitere Backups: das zweite (letztes heiles) bleibt, sonst gilt die normale Aufbewahrung
    for _ in range(5):
        assert not c.backup.run(["folder"])["ok"]
    assert _days(share) == _days(c.backup.local_dir()) == [2, 7, 8]
    with open(sorted(share.glob("*.slipsnap"))[0], "rb") as f:
        backup.extract(f, PASS, tmp_path / "staging")
    assert (tmp_path / "staging/files" / shared[:2] / shared / "1.bin").read_bytes() == original
    assert (tmp_path / "staging/files" / private[:2] / private / "1.bin").exists()

    # Beschädigte Datei in einen anderen Ordner kopiert (neue Änderungszeit): bleibt gemeldet, die heile nicht
    os.utime(_page(c, shared))
    assert not c.backup.run(["folder"])["ok"]
    _page(c, shared).write_bytes(original)
    assert "1 Beleg fehlt" in c.backup.run(["folder"])["error"]

    # Endgültig gelöscht: Hinweis sofort weg, danach wieder normale Aufbewahrung
    assert anna.client.delete(f"/api/docs/{private}").status_code == 200
    assert anna.client.delete(f"/api/docs/{private}/purge").status_code == 200
    assert backup.damaged_text(c) is None
    assert c.backup.run(["folder"])["ok"]
    assert _days(share) == _days(c.backup.local_dir()) == [10, 11]


def _restore(admin, path):
    with open(path, "rb") as f:
        r = admin.client.post("/api/backup/restore", data={"passphrase": PASS}, files={"file": ("b", f)})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("case", ["later", "same run", "no checksums", "new server"])
def test_restoring_a_damaged_backup_does_not_forget_the_damage(app, admin, settings, tmp_path, names, case):
    """Aus einem anderen Grund das neueste Backup eingespielt: Es enthält den kaputten Beleg, die letzte heile Kopie muss
    trotzdem bleiben."""
    c, share = _setup(app, admin, tmp_path)
    d = admin.upload("shared", title="Kaffeemaschine").json()["id"]
    c.ocr.wait(60)
    original = _page(c, d).read_bytes()
    assert c.backup.run(["folder"])["ok"]
    _flip(_page(c, d))
    for _ in range(3 if case == "later" else 1):  # beim ersten Mal steht der Schaden noch nicht in der gesicherten Datenbank
        assert not c.backup.run(["folder"])["ok"]
    if case == "no checksums":
        assert not c.backup.run(["folder"])["ok"]
        (settings.backups_dir / "checksums.json").unlink()
    elif case == "new server":
        (settings.backups_dir / "checksums.json").unlink()
        c.settings_store.update(backup.SETTINGS_KEY, damaged={})
    good, newest = min(share.iterdir()), max(share.iterdir())
    if case != "no checksums":
        _restore(admin, newest)
    assert admin.login().status_code == 200
    c = app.state.ctx
    assert backup.held(c) == [good.name]  # auch schon beim Platzschaffen vor dem ersten neuen Backup
    for _ in range(4):
        assert "1 Beleg fehlt" in c.backup.run(["folder"])["error"]
        assert _days(share)[0] == _days(c.backup.local_dir())[0] == 1 and len(_days(share)) == 3
    assert "„Kaffeemaschine“" in backup.damaged_text(c)

    # Heiles Backup eingespielt: Hinweis weg, wieder normale Aufbewahrung
    _restore(admin, good)
    assert admin.login().status_code == 200
    c = app.state.ctx
    assert _page(c, d).read_bytes() == original
    assert c.backup.run(["folder"])["ok"] and backup.damaged_text(c) is None
    assert len(_days(share)) == 2 and 1 not in _days(share)


def test_backup_without_checksums_keeps_the_present_ones(app, admin, settings, tmp_path, names, monkeypatch):
    """Backups älterer Versionen enthalten keine Prüfsummen: Dann gelten die bisherigen weiter."""
    c, share = _setup(app, admin, tmp_path)
    d = admin.upload("shared").json()["id"]
    c.ocr.wait(60)
    assert c.backup.run(["folder"])["ok"]
    _flip(_page(c, d))
    real = backup._add_bytes
    monkeypatch.setattr(backup, "_add_bytes", lambda tar, name, data: name == "checksums.json" or real(tar, name, data))
    assert not c.backup.run(["folder"])["ok"]
    _restore(admin, max(share.iterdir()))
    assert "1 Beleg fehlt" in app.state.ctx.backup.run(["folder"])["error"] and _days(share) == [1, 2, 3]


def test_strange_checksums_are_ignored_or_rejected(app, admin, settings, tmp_path, names, monkeypatch):
    c, share = _setup(app, admin, tmp_path)
    admin.upload("shared")
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    (settings.backups_dir / "checksums.json").write_text("[1]")
    assert c.backup.run(["folder"])["ok"]
    monkeypatch.setattr(backup, "MAX_CHECKSUMS", 10)
    with open(max(share.iterdir()), "rb") as f, pytest.raises(backup.bc.BackupError, match="unerwarteter Eintrag"):
        backup.extract(f, PASS, tmp_path / "staging")


def test_title_disappears_when_a_receipt_becomes_private(app, admin):
    c = app.state.ctx
    d = admin.upload("shared", title="Kaffeemaschine").json()["id"]
    c.settings_store.update(backup.SETTINGS_KEY, damaged={d: None})
    assert backup.damaged_text(c) == "„Kaffeemaschine“"
    assert admin.client.patch(f"/api/docs/{d}", json={"visibility": "private"}).status_code == 200
    assert backup.damaged_text(c).startswith("1 privates Dokument von ")


def test_retention_with_held_copies_stays_bounded(tmp_path):
    all_ = [f"b{i:02d}" for i in range(20)]
    assert backup.outdated(all_, 3) == all_[:17]
    assert backup.outdated(all_, 3, ["b05"]) == [n for n in all_[:17] if n != "b05"]
    # Ziel mit eigenem Zeitplan: das neueste, das nicht jünger ist als der heile Stand
    assert backup.outdated(["b02", "b09", "b15", "b18"], 1, ["b10"]) == ["b02", "b15"]
    assert backup.outdated(all_, 0, ["b05"]) == []  # „behalten“ 0 löscht wie bisher nichts

    class Ctx:
        settings = SimpleNamespace(backups_dir=tmp_path)

        class settings_store:
            @staticmethod
            def get(*_):
                return {"damaged": {f"d{i}": f"b{i:02d}" for i in range(12)} | {"x": "b04", "y": "b07", "z": None}}
    held = backup.held(Ctx)
    assert len(held) == backup.MAX_HELD and {"b04", "b07"} <= set(held)  # am wichtigsten: wo die meisten Belege heil sind


def test_rewritten_receipt_is_not_damaged(app, admin, tmp_path, names):
    c, share = _setup(app, admin, tmp_path)
    d = admin.upload("shared").json()["id"]
    c.ocr.wait(60)
    assert c.backup.run([])["ok"]
    assert admin.client.patch(f"/api/docs/{d}", json={"visibility": "private"}).status_code == 200  # neu verschlüsselt
    c.ocr.wait(60)
    assert c.backup.run([])["ok"]
    path = c.settings.files_dir / d[:2] / d / "1.g1.bin"
    path.write_bytes(path.read_bytes()[::-1])  # wie beim Geraderücken: neuer Inhalt, neue Änderungszeit
    assert c.backup.run([])["ok"]
    path.write_bytes(b"")  # leer ist sie dagegen immer kaputt
    assert "1 Beleg fehlt" in c.backup.run([])["error"]


def test_change_during_the_backup_repeats_it(app, admin, settings, tmp_path, monkeypatch):
    """„Nur für mich“ mitten im Lauf: Datenbank und Dateien im Backup müssen trotzdem zusammenpassen."""
    c, _ = _setup(app, admin, tmp_path)
    ids = [admin.upload("shared").json()["id"] for _ in range(2)]
    real, done = backup._add_bytes, []

    def add(tar, name, data):
        real(tar, name, data)
        if name == "keys/master.key" and not done:
            done.append(admin.client.patch(f"/api/docs/{ids[0]}", json={"visibility": "private"}).status_code)
    monkeypatch.setattr(backup, "_add_bytes", add)
    res = c.backup.run([])
    assert done == [200] and res["ok"] and len(list(c.backup.local_dir().iterdir())) == 1
    with open(c.backup.local_dir() / res["file"], "rb") as f:
        r = admin.client.post("/api/backup/restore", data={"passphrase": PASS}, files={"file": ("b", f)})
    assert r.status_code == 200, r.text
    checks = json.loads((settings.backups_dir / "checksums.json").read_text())
    assert checks["backup"] == res["file"]  # gehören zu den eingespielten Dateien
    assert admin.login().status_code == 200
    assert [admin.client.get(f"/api/docs/{i}/pages/1").status_code for i in ids] == [200, 200]


def test_damaged_database_stops_the_backup(app, admin, tmp_path, names):
    c, share = _setup(app, admin, tmp_path, keep=1)
    assert c.backup.run(["folder"])["ok"]
    with c.db.transaction() as conn:
        conn.executemany("INSERT INTO audit_log(action, detail) VALUES ('x', ?)", [("y" * 3000,)] * 30)
    data = bytearray(c.settings.db_path.read_bytes())
    for pos in range(len(data) - 40_000, len(data), 4096):
        data[pos] ^= 1
    c.settings.db_path.write_bytes(data)
    res = c.backup.run(["folder"])
    assert not res["ok"] and "Datenbank ist beschädigt" in res["error"]
    assert _days(share) == [1] and [f.suffix for f in c.backup.local_dir().iterdir()] == [".slipsnap"]
    assert admin.client.get("/api/backup/download").status_code == 503
