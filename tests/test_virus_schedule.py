"""Virenscan des Bestands nach Zeitplan."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta

import pytest

from app import health, routes_docs, virusscan
from test_virus import fake_clamd, pdf_bytes, wait_job

DAILY = {"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 4}


@pytest.fixture
def clamd():
    srv = fake_clamd()
    yield srv
    srv.close()


@pytest.fixture
def scanner(app, admin, clamd, monkeypatch):
    """Virenscan eingeschaltet, Zeitplan täglich um 4 Uhr, eingerichtet am 14. Dezember."""
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: None)  # die Texterkennung braucht hier niemand
    r = _save(admin, clamd, schedule=DAILY)
    assert r.status_code == 200, r.text
    app.state.ctx.virus.save(schedule_since="2026-12-14T12:00:00")
    return app.state.ctx.virus


def _save(admin, srv, **more):
    return admin.client.post("/api/virus-scan", json={"enabled": True, "host": "127.0.0.1", "port": srv.getsockname()[1], **more})


def _infected(ctx, owner=1, visibility="shared", key=None, title="Alte Rechnung"):
    """Verseuchtes Dokument aus der Zeit ohne Virenscan"""
    return routes_docs.store_document(ctx, owner, visibility, key or ctx.family_key,
                                      [((virusscan.eicar(), "application/pdf", None), "alt.pdf", title)], {"title": title})[0]


def _clean(ctx, owner):
    """Harmloses privates Dokument"""
    return routes_docs.store_document(ctx, owner, "private", ctx.sessions.keys()[owner],
                                      [((pdf_bytes(), "application/pdf", None), "p.pdf", f"h{owner}")], {"title": "Privat"})[0]


def _job(person):
    return person.client.get("/api/virus-scan/all").json()["job"]


def _titles(person):
    return {w["id"]: w["text"] for w in person.client.get("/api/status").json()["user"]["warnings"]}


def _login(person):
    assert person.login().status_code == 200


def test_schedule_is_off_until_switched_on(app, family, clamd):
    admin, anna = family
    v = app.state.ctx.virus
    assert _save(admin, clamd).json()["schedule"]["enabled"] is False
    assert not v.tick(datetime(2026, 12, 15, 4, 5))
    assert _save(admin, clamd, schedule=DAILY).json()["schedule"] == DAILY
    assert _save(admin, clamd).json()["schedule"] == DAILY  # ohne Angabe bleibt er, wie er ist
    assert _save(admin, clamd, schedule={**DAILY, "hour": 24}).status_code == 422
    assert anna.client.get("/api/virus-scan").status_code == 403
    assert _save(anna, clamd, schedule=DAILY).status_code == 403
    assert _save(admin, clamd, schedule={**DAILY, "enabled": False}).json()["schedule"]["enabled"] is False
    v.save(schedule_since="2026-12-14T12:00:00")
    assert not v.tick(datetime(2026, 12, 15, 4, 5))


def test_daily_scan_of_all_documents(app, family, scanner):
    admin, anna = family
    bad = _infected(app.state.ctx)
    _clean(app.state.ctx, 1)
    _clean(app.state.ctx, 2)
    assert _job(admin) is None
    assert not scanner.tick(datetime(2026, 12, 14, 12, 30))  # eben eingerichtet: der Termin von heute früh zählt nicht
    assert not scanner.tick(datetime(2026, 12, 15, 3, 59))
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert not scanner.tick(datetime(2026, 12, 15, 4, 1))  # nur einmal am Tag
    for person in (admin, anna):
        job = _job(person)
        assert (job["total"], job["done"], job["pages"], job["error"]) == (2, 2, 2, "")
        assert [(f["id"], f["title"], f["signature"], f["page"]) for f in job["found"]] == [(bad, "Alte Rechnung", "Eicar-Test-Signature", 1)]
    assert scanner.tick(datetime(2026, 12, 16, 4, 0))
    # war der Server zum Termin aus, holt er ihn nach
    assert scanner.tick(datetime(2026, 12, 17, 9, 30))
    assert not scanner.tick(datetime(2026, 12, 18, 3, 0))


def test_result_survives_a_restart_without_titles(app, settings, family, scanner):
    from app.main import create_app
    admin, _ = family
    ctx = app.state.ctx
    _infected(ctx)
    _infected(ctx, visibility="private", key=ctx.sessions.keys()[1], title="Geheime Rechnung")
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert {f["title"] for f in _job(admin)["found"]} == {"Alte Rechnung", "Geheime Rechnung"}
    stored = json.dumps(ctx.settings_store.get(virusscan.RUNS_KEY))
    assert "Rechnung" not in stored and "Eicar" in stored

    again = create_app(settings, start_scheduler=False).state.ctx
    job = again.virus.status(1, ctx.sessions.keys()[1])
    assert {f["title"] for f in job["found"]} == {"Alte Rechnung", "Geheime Rechnung"}
    assert not again.virus.tick(datetime(2026, 12, 15, 4, 30))  # niemand angemeldet, alles andere ist geprüft


def test_private_documents_follow_after_the_next_sign_in(app, family, scanner):
    admin, anna = family
    ctx = app.state.ctx
    _infected(ctx)
    secret = _infected(ctx, owner=2, visibility="private", key=ctx.sessions.keys()[2], title="Annas Rechnung")
    assert anna.client.post("/api/logout").status_code == 200
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert set(scanner.results()) == {"shared", "1"}
    assert not scanner.tick(datetime(2026, 12, 15, 8, 0))

    _login(anna)
    assert scanner.tick(datetime(2026, 12, 15, 9, 0))
    assert scanner.results()["2"]["total"] == 1 and scanner.job.parts.keys() == {"2"}  # nur, was noch fehlte
    assert not scanner.tick(datetime(2026, 12, 15, 9, 1))
    assert {f["id"] for f in _job(anna)["found"]} > {secret}
    # Der Administrator erfährt davon, aber nicht den Titel
    assert secret not in {f["id"] for f in _job(admin)["found"]}
    assert _titles(admin)["virus-found"] == (
        "„Alte Rechnung“, 1 privates Dokument von Anna. Private Dokumente sieht und löscht nur ihr Besitzer, "
        "unter Einstellungen → Virenscan.")
    assert "warnings" not in anna.client.get("/api/status").json()["user"]


def test_deleted_or_hidden_finds_disappear(app, family, scanner):
    admin, anna = family
    bad, mine = _infected(app.state.ctx), _infected(app.state.ctx, title="Andere")
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert len(_job(anna)["found"]) == 2
    assert admin.client.patch(f"/api/docs/{mine}", json={"visibility": "private"}).status_code == 200
    assert [f["id"] for f in _job(anna)["found"]] == [bad]
    assert admin.client.delete(f"/api/docs/{bad}").status_code == 200
    assert [f["in_trash"] for f in _job(anna)["found"]] == [True]
    assert admin.client.delete(f"/api/docs/{bad}/purge").status_code == 200
    assert _job(anna)["found"] == [] and [f["id"] for f in _job(admin)["found"]] == [mine]


def test_finds_follow_a_changed_visibility(app, family, scanner):
    admin, anna = family
    ctx = app.state.ctx
    doc = _infected(ctx, owner=2, visibility="private", key=ctx.sessions.keys()[2], title="Annas Rechnung")
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert _job(admin)["found"] == []
    assert anna.client.patch(f"/api/docs/{doc}", json={"visibility": "shared"}).status_code == 200
    assert [f["id"] for f in _job(admin)["found"]] == [doc]  # wie der Hinweis, der hierher führt
    assert scanner.tick(datetime(2026, 12, 16, 4, 0))
    # wieder privat und Anna abgemeldet: nicht neu geprüft, also gilt der Fund weiter
    assert anna.client.patch(f"/api/docs/{doc}", json={"visibility": "private"}).status_code == 200
    assert anna.client.post("/api/logout").status_code == 200
    assert scanner.tick(datetime(2026, 12, 17, 4, 0))
    assert _titles(admin)["virus-found"].startswith("1 privates Dokument von Anna.")


def test_never_scanned_private_documents_are_named(app, family, scanner):
    admin, anna = family
    _infected(app.state.ctx)
    _clean(app.state.ctx, 2)
    assert admin.client.post("/api/virus-scan/all").status_code == 200
    assert wait_job(admin.client)["own_pending"] == 0
    assert _job(anna)["own_pending"] == 1 and _job(anna)["total"] == 1
    assert anna.client.post("/api/virus-scan/all").status_code == 200
    assert wait_job(anna.client)["own_pending"] == 0


def test_signing_out_ends_the_scan_of_private_documents(app, family, scanner, monkeypatch):
    admin, anna = family
    ctx = app.state.ctx
    _infected(ctx)
    _clean(ctx, 2)
    calls = []
    monkeypatch.setattr(virusscan, "scan_bytes", lambda *a: (calls.append(1), ctx.sessions.delete_user(2)))
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert len(calls) == 1 and set(scanner.results()) == {"shared", "1"} and not scanner.job.keys


def test_finds_of_an_aborted_scan_are_kept(app, admin, scanner, monkeypatch):
    bad = _infected(app.state.ctx)
    _infected(app.state.ctx, title="Zweite")
    replies = [virusscan.Infected("Test"), virusscan.Unavailable("weg")]

    def scan(*_):
        raise replies.pop(0)
    monkeypatch.setattr(virusscan, "scan_bytes", scan)
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert _job(admin)["error"] == "weg" and [f["id"] for f in _job(admin)["found"]] == [bad]


def test_time_is_local(app, admin, scanner, monkeypatch):
    """Um Mitternacht zählt der Tag am Server, nicht der in UTC"""
    monkeypatch.setenv("TZ", "Europe/Vienna")
    time.tzset()
    try:
        _infected(app.state.ctx)
        assert scanner.tick(datetime(2026, 12, 15, 4, 0))
        runs = app.state.ctx.settings_store.get(virusscan.RUNS_KEY)
        runs["parts"]["shared"]["finished"] = "2026-12-23T23:01:00+00:00"
        app.state.ctx.settings_store.set(virusscan.RUNS_KEY, runs)
        assert _job(admin)["finished_at"] == "2026-12-24T00:01:00"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_unreachable_scanner_is_retried_and_reported(app, admin, scanner):
    bad = _infected(app.state.ctx)
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    port = scanner.config()["port"]
    scanner.save(port=1)
    tries = [t for t in (datetime(2026, 12, 16, 4, 0) + timedelta(minutes=30 * i) for i in range(60)) if scanner.tick(t)]
    assert [t.strftime("%d %H:%M") for t in tries] == ["16 04:00", "16 05:00", "16 06:00", "16 07:00", "17 04:00", "17 05:00",
                                                       "17 06:00", "17 07:00"]
    job = _job(admin)
    assert "nicht erreichbar" in job["error"] and [f["id"] for f in job["found"]] == [bad]  # der alte Fund gilt weiter
    # Wieder da: der nächste Versuch holt den Termin nach, der Fehler ist weg
    scanner.save(port=port)
    assert scanner.tick(datetime(2026, 12, 18, 4, 0))
    assert _job(admin)["error"] == "" and not scanner.tick(datetime(2026, 12, 18, 5, 0))


def test_hint_when_the_scan_fails_for_days(app, admin, scanner):
    c = app.state.ctx
    ago = lambda **kw: (datetime.now() - timedelta(**kw)).isoformat(timespec="seconds")  # noqa: E731
    scanner.save(schedule_since=ago(hours=30))
    assert health._virus(c) == []
    scanner.save(schedule_since=ago(days=3))
    assert [(w["id"], w["title"], w["text"]) for w in health._virus(c)] == [
        ("virus-overdue", "Seit 3 Tagen kein Virenscan", "Die automatische Prüfung ist nicht gelaufen.")]
    port = scanner.config()["port"]
    scanner.save(port=1)
    _infected(c)
    assert scanner.tick()
    assert "nicht erreichbar" in health._virus(c)[0]["text"]
    scanner.save(schedule={**DAILY, "freq": "weekly"})
    assert health._virus(c) == []
    scanner.save(schedule=DAILY, enabled=False)
    assert health._virus(c) == []
    scanner.save(enabled=True, port=port)
    assert admin.client.post("/api/virus-scan/all").status_code == 200  # auch eine Prüfung von Hand zählt
    wait_job(admin.client)
    assert [w["id"] for w in health._virus(c)] == ["virus-found"]


def test_new_schedule_does_not_catch_up(app, admin, scanner, clamd):
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    before = scanner.config()["schedule_since"]
    _save(admin, clamd, schedule=DAILY, scan_app=False)
    assert scanner.config()["schedule_since"] == before  # andere Einstellung: der Zeitplan läuft weiter
    _save(admin, clamd, schedule={**DAILY, "hour": 10})
    assert scanner.config()["schedule_since"] > before
    scanner.save(schedule_since="2026-12-20T11:00:00")
    assert not scanner.tick(datetime(2026, 12, 20, 11, 1))
    scanner.save(schedule_since="2026-12-20T10:59:00")  # die laufende Stunde zählt noch
    assert scanner.tick(datetime(2026, 12, 20, 11, 1))
    # Virenscan aus und wieder ein: ebenfalls ab jetzt
    scanner.save(schedule_since=before)
    assert admin.client.post("/api/virus-scan", json={"enabled": False, "host": "127.0.0.1"}).status_code == 200
    assert not scanner.tick(datetime(2026, 12, 22, 10, 0))
    _save(admin, clamd)
    assert scanner.config()["schedule_since"] > before


def test_weekly_and_monthly(app, admin, scanner):
    scanner.save(schedule={**DAILY, "freq": "weekly", "weekday": 2})
    days = [d for d in range(15, 32) if scanner.tick(datetime(2026, 12, d, 4, 0))]
    assert days == [16, 23, 30]
    scanner.save(schedule={**DAILY, "freq": "monthly", "day": 28}, schedule_since="2027-01-01T00:00:00")
    assert not scanner.tick(datetime(2027, 1, 27, 23, 0)) and scanner.tick(datetime(2027, 1, 28, 4, 0))


def test_only_one_scan_at_a_time(app, family, scanner, monkeypatch):
    admin, anna = family
    _infected(app.state.ctx)
    entered, go = threading.Event(), threading.Event()
    real = virusscan.scan_bytes

    def slow(*args):
        entered.set()
        assert go.wait(20)
        real(*args)
    monkeypatch.setattr(virusscan, "scan_bytes", slow)
    t = threading.Thread(target=scanner.tick, args=(datetime(2026, 12, 15, 4, 0),))
    t.start()
    assert entered.wait(20)
    try:
        assert _job(anna)["running"] and _job(anna)["total"] == 1
        r = admin.client.post("/api/virus-scan/all")
        assert r.status_code == 409 and r.json()["detail"] == "Prüfung läuft bereits"
        assert not scanner.tick(datetime(2026, 12, 15, 4, 1))
    finally:
        go.set()
        t.join(20)
    assert not _job(admin)["running"] and len(_job(admin)["found"]) == 1


def test_stopped_scan_does_not_count(app, admin, scanner, monkeypatch):
    """Beim Beenden oder Wiederherstellen eines Backups darf der Lauf nichts mehr in die Datenbank schreiben."""
    _infected(app.state.ctx)
    _infected(app.state.ctx, title="Zweite")
    calls = []
    monkeypatch.setattr(virusscan, "scan_bytes", lambda *a: (calls.append(1), scanner.stop()))
    scanner.tick(datetime(2026, 12, 15, 4, 0))
    assert len(calls) == 1 and scanner.results() == {} and not scanner.busy


def test_wrong_clock(app, admin, scanner):
    assert scanner.tick(datetime(2031, 1, 1, 4, 0))
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))  # Uhr wieder richtig: der Lauf „aus der Zukunft“ zählt nicht
    scanner.save(schedule_since="2031-01-01T00:00:00")
    assert not scanner.tick(datetime(2026, 12, 16, 2, 0))
    assert scanner.tick(datetime(2026, 12, 16, 4, 0))


def test_scheduler_starts_and_stops_with_the_app(settings):
    from app.context import AppContext
    ctx = AppContext.create(settings)
    ctx.start(trash_delay=3600)
    names = {t.name for t in threading.enumerate()}
    ctx.stop()
    assert "virus-scheduler" in names
    ctx.virus._thread.join(10)
    assert not ctx.virus._thread.is_alive()


def test_status_does_not_depend_on_private_documents_of_others(app, family, scanner):
    """Sonst erfährt jeder, wie viele private Dokumente die anderen haben und wann eines dazukommt."""
    admin, anna = family
    _clean(app.state.ctx, 2)
    assert scanner.tick(datetime(2026, 12, 15, 4, 0))
    before = anna.client.get("/api/virus-scan/all").json()
    assert before["job"]["total"] == 1
    _clean(app.state.ctx, 1)
    assert anna.client.get("/api/virus-scan/all").json() == before


def test_running_scan_counts_only_visible_documents(app, family, scanner, monkeypatch):
    """Sonst zeigt der Zähler, wie viele private Dokumente die anderen haben."""
    admin, anna = family
    _infected(app.state.ctx)
    _clean(app.state.ctx, 2)
    entered, go = threading.Event(), threading.Event()
    real = virusscan.scan_bytes

    def slow(*args):
        entered.set()
        assert go.wait(20)
        real(*args)
    monkeypatch.setattr(virusscan, "scan_bytes", slow)
    t = threading.Thread(target=scanner.tick, args=(datetime(2026, 12, 15, 4, 0),))
    t.start()
    assert entered.wait(20)
    try:
        assert [(_job(p)["running"], _job(p)["total"]) for p in (admin, anna)] == [(True, 1), (True, 2)]
    finally:
        go.set()
        t.join(20)
