"""Hinweise für Administratoren über der Belegliste."""
from __future__ import annotations

import logging
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app import backup, health, server

PASS = "korrekt-pferd-batterie"


@pytest.fixture(autouse=True)
def plenty_of_space(monkeypatch):
    _free(monkeypatch, 100)
    monkeypatch.setenv(server.EXPIRES, "")  # nach dem Test wieder wie vorher


def _free(monkeypatch, gib):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr("shutil.disk_usage", lambda p: usage(0, 0, gib * backup.GIB))


def _warnings(person):
    return person.client.get("/api/status").json()["user"].get("warnings")


def _titles(person):
    return [w["title"] for w in _warnings(person)]


def _ago(**kw):
    return (datetime.now() - timedelta(**kw)).isoformat(timespec="seconds")


def _cert(path, days):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "belege.example.test")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - timedelta(days=90)).not_valid_after(now + timedelta(days=days)).sign(key, hashes.SHA256()))
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return path


def test_expiring_certificate(family, tmp_path, caplog):
    admin, anna = family
    pem = tmp_path / "fullchain.pem"
    server.note_expiry(_cert(pem, 60))
    assert _warnings(admin) == [] and not caplog.records
    for days, title in ((10, "Zertifikat läuft in 10 Tagen ab"), (1, "Zertifikat läuft morgen ab"),
                        (-3, "Zertifikat ist abgelaufen")):
        caplog.clear()
        server.note_expiry(_cert(pem, days))
        assert _titles(admin) == [title]
        assert [r.levelno for r in caplog.records] == [logging.WARNING] and "Zertifikat" in caplog.text
    # Die Datei wurde schon ersetzt, ausgeliefert wird bis zum Neustart aber noch das alte
    _cert(pem, 60)
    assert _titles(admin) == ["Zertifikat ist abgelaufen"]
    assert "warnings" not in anna.client.get("/api/status").json()["user"]
    assert admin.client.post("/api/logout").status_code == 200
    assert admin.client.get("/api/status").json()["user"] is None


def test_unreadable_certificate_does_not_stop_the_start(tmp_path, monkeypatch, admin):
    (tmp_path / "x.pem").write_text("kein Zertifikat")
    server.note_expiry(tmp_path / "x.pem")
    server.note_expiry(tmp_path / "fehlt.pem")
    assert _warnings(admin) == []


def test_no_backup_for_too_long(app, family, tmp_path):
    admin, anna = family
    c = app.state.ctx
    share = tmp_path / "share"
    share.mkdir()
    prov = c.backup.provider("folder")
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    c.settings_store.update(backup.SETTINGS_KEY, passphrase_set_at=_ago(days=40))
    prov.configure({"path": str(share)})
    sched = {"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 3, "keep": 5}
    r = admin.client.post("/api/backup/targets/folder/schedule", json={**sched, "freq": "monthly"})
    assert r.status_code == 200 and _warnings(admin) == []  # gerade eingeschaltet, noch nichts überfällig
    prov.save(schedule_since=_ago(days=33))
    assert _warnings(admin) == []
    prov.save(schedule_since=_ago(days=35))
    w, = _warnings(admin)
    assert w["title"] == "Seit 35 Tagen kein Backup" and w["href"] == "#/backup" and "Ordner / NFS" in w["text"]
    assert "once" not in w and "warnings" not in anna.client.get("/api/status").json()["user"]

    prov.save(schedule=sched)
    assert c.backup.run(["folder"])["ok"] and _warnings(admin) == []
    share.rename(tmp_path / "weg")
    assert not c.backup.run(["folder"])["ok"] and _warnings(admin) == []  # ein Aussetzer ist noch kein Hinweis
    last = prov.config()["last"]
    assert last["ok_at"] and not last["ok"]
    prov.save(last={**last, "ok_at": _ago(days=5)})
    w, = _warnings(admin)
    assert w["title"] == "Seit 5 Tagen kein Backup" and last["error"] in w["text"]
    # Entsteht gar kein Backup mehr, ist das der Grund, nicht die letzte Übertragung
    prov.save(last={"ok": True, "at": _ago(days=6), "file": "x"})
    c.settings_store.update(backup.SETTINGS_KEY, last_run={"ok": False, "started": _ago(days=0), "error": "Platte voll"})
    assert "Platte voll" in _warnings(admin)[0]["text"]


def test_hint_once_when_nothing_is_scheduled(app, admin, tmp_path):
    assert _warnings(admin) == []  # Backup nie eingerichtet: README und Einstellungen reichen
    admin.client.post("/api/backup/passphrase", json={"passphrase": PASS})
    w, = _warnings(admin)
    assert w["once"] is True and w["id"] and w["href"] == "#/backup" and "automatisch" in w["title"]
    admin.client.post("/api/backup/targets/server/schedule", json={"enabled": True, "hour": 3, "keep": 5})
    assert _warnings(admin) == []


def test_damaged_receipts_and_low_space(app, family, monkeypatch):
    admin, anna = family
    c = app.state.ctx
    d1 = admin.upload("shared", title="Kaffeemaschine").json()["id"]
    d2 = anna.upload("private", title="Geheimes Geschenk").json()["id"]
    c.settings_store.update(backup.SETTINGS_KEY, damaged={
        d1: "SlipSnap-Backup-2026-03-12_030000.slipsnap", d2: "SlipSnap-Backup-2026-03-10_030000.slipsnap"})
    w, = _warnings(admin)
    assert "„Kaffeemaschine“, 1 privates Dokument von Anna" in w["text"] and "bis 10.03.2026" in w["text"]
    assert "Geschenk" not in str(w)
    _free(monkeypatch, 1.4)
    assert [w["id"] for w in _warnings(admin)] == ["damaged", "disk"] and "1,4 GB" in _warnings(admin)[1]["text"]


def test_mail_notices_are_included_and_errors_never_block_the_login(app, admin, monkeypatch, caplog):
    c = app.state.ctx
    note = {"id": "mail-1", "title": "Neu", "text": "x", "href": "#/email-import/1", "once": True}
    monkeypatch.setattr(c.mail, "warnings", lambda: [note], raising=False)
    assert _warnings(admin) == [note]

    def broken():
        raise RuntimeError("kaputt")
    monkeypatch.setattr(c.mail, "warnings", broken, raising=False)
    _free(monkeypatch, 1)
    assert [w["id"] for w in _warnings(admin)] == ["disk"] and "kaputt" in caplog.text
    assert health.warnings(c)
