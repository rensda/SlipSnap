"""Sitzungen: andere Geräte abmelden, kurze Lebensdauer nicht angemeldeter Sitzungen."""
import time

import pytest
from webauthn.helpers import bytes_to_base64url

from conftest import new_client

from app import sessions as sessions_mod
from app.sessions import SessionStore


def _second_device(app, person):
    other = new_client(app)
    r = other.post("/api/recover", json={"username": "rene", "recovery_code": person.recovery_code})
    assert r.status_code == 200
    assert other.get("/api/docs").status_code == 200
    return other


def test_passphrase_change_logs_out_other_devices(app, admin):
    other = _second_device(app, admin)
    assert admin.client.post("/api/passphrase", json={"passphrase": "neu-und-geheim-1"}).status_code == 200
    assert other.get("/api/docs").status_code == 401
    assert admin.client.get("/api/docs").status_code == 200


def test_recovery_code_renewal_logs_out_other_devices(app, admin):
    other = _second_device(app, admin)
    assert admin.client.post("/api/recovery-code").status_code == 200
    assert other.get("/api/docs").status_code == 401
    assert admin.client.get("/api/docs").status_code == 200


def test_passkey_delete_logs_out_other_devices(app, admin):
    other = _second_device(app, admin)
    assert admin._register(admin.client.post("/api/passkeys/begin")).status_code == 200
    pks = admin.client.get("/api/passkeys").json()["passkeys"]
    assert len(pks) == 2
    assert other.get("/api/docs").status_code == 200
    assert admin.client.delete(f"/api/passkeys/{pks[1]['id']}").status_code == 200
    assert other.get("/api/docs").status_code == 401
    assert admin.client.get("/api/docs").status_code == 200


def test_admin_removing_own_passkey_logs_out_other_devices(app, admin):
    other = _second_device(app, admin)
    assert admin._register(admin.client.post("/api/passkeys/begin")).status_code == 200
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == "rene")
    pks = admin.client.get(f"/api/users/{me}/passkeys").json()["passkeys"]
    assert len(pks) == 2
    assert admin.client.delete(f"/api/users/{me}/passkeys/{pks[1]['id']}").status_code == 200
    assert other.get("/api/docs").status_code == 401
    assert admin.client.get("/api/docs").status_code == 200


def test_bad_passkey_id_is_404_not_500(admin):
    r = admin.client.delete("/api/passkeys/!!")
    assert r.status_code in (400, 404)


def test_anonymous_sessions_are_short_lived_and_capped(monkeypatch):
    store = SessionStore(30 * 86400)
    s = store.create()
    assert s.expires_at <= time.time() + sessions_mod.PENDING_TTL + 1
    s.user_id, s.user_key = 1, b"k" * 32
    logged_in = store.rotate(s)
    assert logged_in.expires_at > time.time() + 29 * 86400

    monkeypatch.setattr(sessions_mod, "MAX_ANONYMOUS", 5)
    for _ in range(20):
        store.create()
    anon = [v for v in store._items.values() if v.user_id is None]
    assert len(anon) == 5
    assert store.get(logged_in.sid) is logged_in


def test_adding_passkey_with_new_passphrase_logs_out_other_devices(app, admin):
    other = _second_device(app, admin)
    r = admin._register(admin.client.post("/api/passkeys/begin"), passphrase="ganz-neu-und-geheim-1")
    assert r.status_code == 200
    assert other.get("/api/docs").status_code == 401
    assert admin.client.get("/api/docs").status_code == 200


def test_unlock_rechecks_tries_for_waiting_requests(app):
    from conftest import Person

    from app.routes_auth import MAX_UNLOCK_TRIES
    p = Person(app, prf=False)
    assert p.setup(passphrase="sehr-geheim-123").status_code == 200
    p.client.post("/api/logout")
    assert p.login().json()["need_unlock"] is True
    # Wie eine parallele Anfrage, die schon vor dem letzten Fehlversuch auf die Datenbank wartete:
    # das Pending-Objekt ist noch da, der Zähler aber schon am Limit.
    session = next(s for s in app.state.ctx.sessions._items.values() if s.pending.get("kind") == "unlock")
    session.pending["tries"] = MAX_UNLOCK_TRIES
    assert p.client.post("/api/unlock", json={"passphrase": "sehr-geheim-123"}).status_code == 401


@pytest.mark.parametrize("prf_added", [False, True])
def test_unlock_fails_after_passkey_was_deleted(app, prf_added):
    """Passkey zwischen Passkey-Prüfung und Passphrase gelöscht (gestohlenes Handy): keine Sitzung mehr."""
    from conftest import Person
    p = Person(app, prf=False)
    assert p.setup(passphrase="sehr-geheim-123").status_code == 200
    thief = Person(app)
    thief.auth.creds = dict(p.auth.creds)  # derselbe Passkey, mit oder ohne PRF-Wert
    thief.auth.prf = prf_added
    assert p._register(p.client.post("/api/passkeys/begin")).status_code == 200
    assert thief.login().json()["need_unlock"] is True

    stolen = bytes_to_base64url(next(iter(thief.auth.creds)))
    assert p.client.delete(f"/api/passkeys/{stolen}").status_code == 200
    r = thief.client.post("/api/unlock", json={"passphrase": "sehr-geheim-123"})
    assert r.status_code == 401, r.text
    assert thief.client.get("/api/docs").status_code == 401
    # der Vorgang ist beendet, nicht nur dieser Versuch
    assert thief.client.post("/api/unlock", json={"passphrase": "sehr-geheim-123"}).status_code == 400
