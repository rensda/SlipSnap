"""Startseite aus Widgets: Zahlen eines Monats, Offenes, Zustand des Servers und die eigene Zusammenstellung."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from app import backup, docmeta, routes_home, virusscan
from conftest import new_client

EMPTY = {"count": 0, "total": "0.00"}


@pytest.fixture(autouse=True)
def no_ocr(app, monkeypatch):
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: None)  # die Texterkennung braucht hier niemand


@pytest.fixture
def heute(monkeypatch):
    def set_today(y, m, d):
        class Day(date):
            @classmethod
            def today(cls):
                return cls(y, m, d)
        monkeypatch.setattr(routes_home, "date", Day)
    set_today(2026, 12, 23)
    return set_today


def _add(person, day, amount=None, merchant="BILLA", vis="shared", **meta):
    i = person.upload(vis).json()["id"]
    r = person.client.patch(f"/api/docs/{i}", json={"title": merchant, "merchant": merchant, "amount": amount,
                                                    "doc_date": day, **meta})
    assert r.status_code == 200, r.text
    return i


def _home(person, month=None):
    r = person.client.get("/api/home", params={"month": month} if month else {})
    assert r.status_code == 200, r.text
    return r.json()


def _sql(app, sql, *args):
    with app.state.ctx.db.transaction() as conn:
        conn.execute(sql, args)


def _category(person, name):
    return next(k for k in person.client.get("/api/categories").json()["categories"] if k["name"] == name)


def _ago(**kw):
    return (datetime.now() - timedelta(**kw)).isoformat(timespec="seconds")


def test_month_with_last_year_and_whole_year(app, admin, heute):
    food = _category(admin, "Lebensmittel")
    a = _add(admin, "2026-12-01", "18,40", category_id=food["id"])
    b = _add(admin, "2026-12-20", "100", "Möbel Muster", "private")
    c = _add(admin, "2026-12-20", "2,00", "  Bäckerei   Beispiel ", category_id=food["id"])
    for n, i in enumerate((c, a, b)):  # erfasst in dieser Reihenfolge
        _sql(app, "UPDATE documents SET created_at=? WHERE id=?", f"2026-12-21T10:00:0{n}Z", i)
    _add(admin, "2026-03-31", "7")
    _add(admin, "2025-12-23", "30")
    _add(admin, "2025-12-24", "5")
    _add(admin, "2024-02-10", "1")
    h = _home(admin)
    assert (h["month"], h["today"], h["first_month"]) == ("2026-12", "2026-12-23", "2024-02")
    assert (h["days_in_month"], h["until"]) == (31, 23)
    assert (h["count"], h["total"]) == (3, "120.40")
    assert h["days"] == [{"day": 1, "count": 1, "total": "18.40"}, {"day": 20, "count": 2, "total": "102.00"}]
    assert h["prev"] == {"year": 2025, "count": 2, "total": "35.00", "same": "30.00",
                         "days": [{"day": 23, "count": 1, "total": "30.00"}, {"day": 24, "count": 1, "total": "5.00"}]}
    assert [d["id"] for d in h["docs"]] == [b, c, a]  # am selben Tag der zuletzt erfasste zuerst
    assert h["docs"][1] == {
        "id": c, "name": "Bäckerei Beispiel", "amount": "2.00", "currency": "EUR", "date": "2026-12-20", "day": 20,
        "created_at": "2026-12-21T10:00:00Z", "category": {k: food[k] for k in ("id", "name", "color")}, "doc_type": "Sonstiges",
        "counted": True, "visibility": "shared", "origin": "photo"}
    assert h["categories"] == [{"id": None, "name": "Ohne Kategorie", "color": "#C7C7CC", "count": 1, "total": "100.00"},
                               {"id": food["id"], "name": "Lebensmittel", "color": food["color"], "count": 2, "total": "20.40"}]
    assert h["year"]["year"] == 2026 and h["year"]["total"] == "127.40"
    assert [m["month"] for m in h["year"]["months"]] == list(range(1, 13))
    assert h["year"]["months"][1] == {"month": 2, **EMPTY} and h["year"]["months"][2] == {"month": 3, "count": 1, "total": "7.00"}
    assert h["status"]["documents"] == 7 and h["widgets"] is None
    # vergangener Monat: ganz; Summen wie in der Übersicht
    past = _home(admin, "2025-12")
    assert (past["until"], past["total"], past["prev"]["count"], past["year"]["total"]) == (31, "35.00", 0, "35.00")
    ov = {y["year"]: y["total"] for y in admin.client.get("/api/docs/overview").json()["years"]}
    assert ov == {2026: "127.40", 2025: "35.00", 2024: "1.00"}


def test_recent_are_the_last_six_captured(app, admin, heute):
    ids = [_add(admin, f"20{20 + n}-01-01", "1", f"Laden {n}") for n in range(8)]
    for n, i in enumerate(ids):
        _sql(app, "UPDATE documents SET created_at=? WHERE id=?", f"2026-12-22T10:00:{59 - n}Z", i)
    h = _home(admin)
    assert [d["id"] for d in h["recent"]] == ids[:6] and h["docs"] == [] and h["first_month"] == "2020-01"


def test_nothing_captured_yet(admin, heute):
    h = _home(admin)
    assert h["first_month"] is None and h["until"] == 23
    assert (h["count"], h["total"], h["days"], h["docs"], h["recent"], h["categories"]) == (0, "0.00", [], [], [], [])
    assert h["prev"] == {"year": 2025, **EMPTY, "same": "0.00", "days": []}
    assert h["year"]["total"] == "0.00" and len(h["year"]["months"]) == 12
    assert h["todo"] == {"uncategorized": {"count": 0, "names": []}, "no_text": {"count": 0, "docs": []},
                         "mail": {"count": 0, "accounts": []}}
    assert h["status"] == {"documents": 0, "backup": {"on": False, "last": None, "ok": False},
                           "virus": {"on": False, "last": None, "ok": False, "found": 0}}


def test_length_of_months_and_leap_years(admin, heute):
    for month, length in (("2026-02", 28), ("2024-02", 29), ("2000-02", 29), ("2100-02", 28), ("2026-04", 30), ("2027-01", 31)):
        h = _home(admin, month)
        assert (h["month"], h["days_in_month"], h["until"], h["count"]) == (month, length, length, 0)
    for bad in ("2026-13", "2026-00", "2026-1", "0000-01", "26-01", "2026-01-01", "abc", " 2026-01", "2026-01\n", "٢٠٢٦-01"):
        assert admin.client.get("/api/home", params={"month": bad}).status_code == 422, bad
    assert _home(admin, "0001-01")["prev"]["year"] == 0


def test_last_year_around_february_29(admin, heute):
    _add(admin, "2027-02-28", "10")
    _add(admin, "2028-02-28", "20")
    _add(admin, "2028-02-29", "40")
    heute(2028, 2, 29)  # im Vorjahr gibt es diesen Tag nicht
    h = _home(admin)
    assert (h["until"], h["total"], h["prev"]["same"], h["prev"]["total"]) == (29, "60.00", "10.00", "10.00")
    heute(2029, 2, 28)  # im Vorjahr gab es einen Tag mehr
    h = _home(admin)
    assert (h["until"], h["prev"]["same"], h["prev"]["total"]) == (28, "20.00", "60.00")


def test_dated_later_than_today(admin, heute):
    _add(admin, "2026-12-27", "10")
    _add(admin, "2025-12-27", "3")
    _add(admin, "2025-12-28", "4")
    _add(admin, "2027-01-05", "99")
    h = _home(admin)
    assert (h["until"], h["total"], h["prev"]["same"]) == (27, "10.00", "3.00")
    assert h["year"]["total"] == "10.00" and _home(admin, "2027-01")["total"] == "99.00"


def test_currency_deposit_and_uncounted(admin, heute):
    _add(admin, "2026-12-02", "50")
    _add(admin, "2026-12-02", "70", "Shop Übersee", currency="USD")
    _add(admin, "2026-12-03", "12,60", "Getränke Muster", doc_type="Pfandbon")
    _add(admin, "2026-12-04", "200", "Ausgelegt", uncounted=True)
    _add(admin, "2026-12-05", None, "Garantiekarte")
    h = _home(admin)
    assert (h["count"], h["total"], h["year"]["total"], h["categories"][0]["total"]) == (5, "37.40", "37.40", "37.40")
    assert [(d["day"], d["count"], d["total"]) for d in h["days"]] == \
        [(2, 2, "50.00"), (3, 1, "-12.60"), (4, 1, "0.00"), (5, 1, "0.00")]
    docs = {d["name"]: (d["amount"], d["currency"], d["counted"]) for d in h["docs"]}
    assert docs == {"BILLA": ("50.00", "EUR", True), "Shop Übersee": ("70.00", "USD", True), "Garantiekarte": (None, None, True),
                    "Ausgelegt": ("200.00", "EUR", False), "Getränke Muster": ("-12.60", "EUR", True)}


def test_private_documents_of_others_change_nothing(app, family, heute):
    admin, anna = family
    _add(admin, "2026-12-01", "10", "Gemeinsam")
    c = app.state.ctx
    c.virus.save(enabled=True, host="127.0.0.1", scan_app=False)  # beim Hochladen wird nicht geprüft
    found = lambda *ids: {"parts": {  # noqa: E731
        "shared": {"total": 1, "started": "2026-12-20T03:00:00+00:00", "finished": "2026-12-20T03:01:00+00:00", "error": "",
                   "found": []},
        "2": {"total": 1, "started": "2026-12-19T03:00:00+00:00", "finished": "2026-12-19T03:01:00+00:00", "error": "",
              "found": [{"id": i, "page": 1, "signature": "Test"} for i in ids]}}}
    c.settings_store.set(virusscan.RUNS_KEY, found())
    before = _home(admin)
    secret = [_add(anna, day, "999", "Geheim", "private") for day in ("2026-12-01", "2026-12-30", "2025-12-05", "2001-01-01")]
    _sql(app, "UPDATE documents SET ocr_status='failed' WHERE id=?", secret[0])
    c.settings_store.set(virusscan.RUNS_KEY, found(secret[0]))
    assert _home(admin) == before
    assert before["status"]["virus"]["ok"] and before["until"] == 23
    h = _home(anna)
    assert (h["count"], h["total"], h["until"], h["first_month"], h["status"]["documents"]) == (3, "2008.00", 30, "2001-01", 5)
    assert h["todo"]["no_text"] == {"count": 1, "docs": [{"id": secret[0], "name": "Geheim"}]}
    assert (h["status"]["virus"]["found"], h["status"]["virus"]["ok"]) == (1, False)
    assert h["todo"]["mail"] is None and h["status"]["backup"] is None  # nur für Administratoren
    # Papierkorb zählt nirgends mit
    assert anna.client.delete(f"/api/docs/{secret[3]}").status_code == 200
    assert (_home(anna)["first_month"], _home(anna)["status"]["documents"]) == ("2025-12", 4)
    assert new_client(app).get("/api/home").status_code == 401


def test_todo(app, admin, heute):
    food = _category(admin, "Lebensmittel")["id"]
    for day, name in (("2026-12-05", "Thalia"), ("2026-12-04", "THALIA "), ("2026-12-03", "Müller"), ("2025-01-02", "Baumarkt"),
                      ("2025-01-01", "Zu alt")):
        _add(admin, day, "1", name)
    _add(admin, "2026-12-06", "1", "Einsortiert", category_id=food)
    failed = [_add(admin, f"2026-11-{n:02d}", "1", f"Unleserlich {n}", category_id=food) for n in range(1, 23)]
    _sql(app, "UPDATE documents SET ocr_status='failed' WHERE id IN (SELECT value FROM json_each(?))", json.dumps(failed))
    c = app.state.ctx
    c.mail.add_account(host="a.example.test", skipped_log=[{"subject": "x"}, {"subject": "y"}])
    c.mail.add_account(host="b.example.test")
    c.mail.add_account(host="c.example.test", skipped_log=[{"subject": "z"}])
    t = _home(admin)["todo"]
    assert t["uncategorized"] == {"count": 5, "names": ["Thalia", "Müller", "Baumarkt"]}
    assert t["no_text"]["count"] == 22 and [d["id"] for d in t["no_text"]["docs"]] == failed[:1:-1]
    assert t["mail"] == {"count": 3, "accounts": [{"id": 1, "count": 2}, {"id": 3, "count": 1}]}


def test_backup_status(app, admin):
    c = app.state.ctx
    status = lambda: _home(admin)["status"]["backup"]  # noqa: E731
    save = lambda **k: c.settings_store.update(backup.SETTINGS_KEY, **k)  # noqa: E731
    assert admin.client.post("/api/backup/passphrase", json={"passphrase": "korrekt-pferd-batterie"}).status_code == 200
    assert status() == {"on": True, "last": None, "ok": False}
    at, old = _ago(hours=3), _ago(days=5)
    save(last_run={"ok": True, "started": at, "ok_at": at, "file": "x"})
    assert status() == {"on": True, "last": at, "ok": True}
    save(last_run={"ok": False, "started": at, "ok_at": old, "error": "Platte voll"})
    assert status() == {"on": True, "last": old, "ok": False}
    # gelungen, aber laut Zeitplan längst wieder fällig
    save(last_run={"ok": True, "started": old, "ok_at": old, "file": "x"}, schedule_since=_ago(days=9),
         schedule={"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 3, "keep": 3})
    assert status() == {"on": True, "last": old, "ok": False}


def test_virus_status(app, family):
    admin, anna = family
    c = app.state.ctx
    bad = _add(admin, "2026-12-01", "1")
    c.virus.save(enabled=True, host="127.0.0.1", schedule={"enabled": True, "freq": "daily", "weekday": 0, "day": 1, "hour": 4})

    def part(started=None, error="", found=(), total=1):
        utc = started and virusscan._utc(datetime.fromisoformat(started))
        return {"total": total, "started": utc, "finished": utc, "error": error,
                "found": [{"id": i, "page": 1, "signature": "Test"} for i in found]}

    def status(person, **parts):
        c.settings_store.set(virusscan.RUNS_KEY, {"parts": {k.strip("_"): v for k, v in parts.items()}})
        return tuple(_home(person)["status"]["virus"].values())
    new, older, old = _ago(hours=1), _ago(hours=9), _ago(days=5)
    assert status(admin) == (True, None, False, 0)
    assert status(admin, shared=part(new), _1=part(older), _2=part(old, "Fehler")) == (True, older, True, 0)
    assert status(anna, shared=part(new), _1=part(older), _2=part(old, "Fehler")) == (True, old, False, 0)
    assert status(admin, shared=part(new), _1=part(old)) == (True, old, True, 0)  # Private erst nach der Anmeldung
    assert status(admin, shared=part(new), _1=part(old, total=0)) == (True, new, True, 0)
    assert status(admin, shared=part(old)) == (True, old, False, 0)  # überfällig
    assert status(admin, shared=part(None, "nicht erreichbar")) == (True, None, False, 0)
    # der Fund steht noch bei Anna, der Beleg gehört inzwischen allen
    assert status(admin, shared=part(new), _2=part(new, found=[bad, "gelöscht"])) == (True, new, False, 1)
    c.virus.save(enabled=False)
    assert _home(admin)["status"]["virus"] == {"on": False, "last": new, "ok": False, "found": 1}


def test_one_broken_part_does_not_break_the_page(app, admin, heute):
    _add(admin, "2026-12-01", "10")
    keys = (backup.SETTINGS_KEY, virusscan.SETTINGS_KEY, "mail_import", "home/1")
    for key in keys:
        _sql(app, "INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)", key, b"unlesbar")
    h = _home(admin)
    assert h["total"] == "10.00" and h["status"] == {"documents": 1, "backup": None, "virus": None}
    assert h["todo"]["mail"] is None and h["todo"]["uncategorized"]["count"] == 1 and h["widgets"] is None
    _sql(app, "DELETE FROM settings WHERE key=?", backup.SETTINGS_KEY)
    assert _home(admin)["status"]["backup"] == {"on": False, "last": None, "ok": False}  # jeder Teil für sich


def test_documents_are_decrypted_once(app, admin, heute, monkeypatch):
    ids = [_add(admin, f"2026-12-0{n}", "1") for n in range(1, 5)]
    seen, load = [], docmeta.load
    monkeypatch.setattr(docmeta, "load", lambda blob, dek, i: seen.append(i) or load(blob, dek, i))
    _home(admin)
    assert sorted(seen) == sorted(ids)


def test_widgets_are_kept_per_user_and_removed_with_him(app, family):
    admin, anna = family
    put = lambda p, w: p.client.put("/api/home/widgets", json={"widgets": w})  # noqa: E731
    mine = [{"id": "jahr", "size": "l"}, {"id": "bon", "size": "s"}, {"id": "kurve", "size": "m"}]
    r = put(admin, mine)
    assert r.status_code == 200 and r.json() == {"widgets": mine}
    assert _home(admin)["widgets"] == mine and _home(anna)["widgets"] is None
    assert put(anna, []).json() == {"widgets": []} and _home(anna)["widgets"] == []  # alles entfernt ist nicht „nie geändert“
    for bad in ([{"id": "wetter", "size": "s"}], [{"id": "bon", "size": "xl"}], [{"id": "bon"}], "bon",
                [{"id": "bon", "size": "s"}, {"id": "bon", "size": "m"}]):
        assert put(admin, bad).status_code == 422, bad
    assert admin.client.put("/api/home/widgets", json={}).status_code == 422
    assert _home(admin)["widgets"] == mine
    every = [{"id": i, "size": "s"} for i in ("suche kurve summe bon kalender todo zuletzt kategorien jahr favoriten "
                                              "dokumente status").split()]
    assert put(admin, every).json() == {"widgets": every}
    assert put(admin, None).json() == {"widgets": None} and _home(admin)["widgets"] is None

    def stored():
        with app.state.ctx.db.connect() as conn:
            return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings WHERE key LIKE 'home/%'")}
    put(admin, mine)
    assert set(stored()) == {"home/1", "home/2"} and b"jahr" not in stored()["home/1"]
    assert admin.client.delete("/api/users/2").status_code == 200
    assert set(stored()) == {"home/1"}
