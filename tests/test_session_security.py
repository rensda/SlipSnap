"""Sitzungen: andere Geräte abmelden, kurze Lebensdauer nicht angemeldeter Sitzungen."""
import threading
import time

import pytest
from webauthn.helpers import bytes_to_base64url

from conftest import new_client

from app import keys
from app import sessions as sessions_mod
from app import storage
from app.sessions import COOKIE, SessionStore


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


@pytest.mark.parametrize("path, body", [
    ("/api/upload-token", None), ("/api/recovery-code", None), ("/api/passphrase", {"passphrase": "vom-dieb-gesetzt"})])
def test_waiting_request_of_a_revoked_session_changes_nothing(app, admin, path, body):
    """Gestohlenes Handy: Seine Anfrage wartet auf die Datenbank, während das andere Gerät es abmeldet."""
    c = app.state.ctx
    thief = _second_device(app, admin)

    def wraps():
        with c.db.connect() as conn:
            return [tuple(r) for r in conn.execute("SELECT kind, wrapped FROM key_wraps ORDER BY kind")]
    before = wraps()
    answer = []
    with c.db.transaction():
        t = threading.Thread(target=lambda: answer.append(thief.post(path, json=body)))
        t.start()
        time.sleep(0.5)  # angemeldet war die Sitzung noch, jetzt wartet die Anfrage
        assert t.is_alive()
        c.sessions.delete_user(1, keep=admin.client.cookies.get(COOKIE))
    t.join(20)
    assert answer[0].status_code == 401
    assert wraps() == before
    assert admin.client.get("/api/docs").status_code == 200


def _while_waiting(c, send, change):
    """Antwort auf eine Anfrage, die schon geprüft ist und auf die Datenbank wartet, während sich etwas ändert"""
    answer = []
    with c.db.transaction() as conn:
        t = threading.Thread(target=lambda: answer.append(send()))
        t.start()
        time.sleep(0.5)
        assert t.is_alive()
        change(conn)
    t.join(20)
    return answer[0]


ADMIN_REQUESTS = [
    ("POST", "/api/users", {"username": "evil", "display_name": "E", "is_admin": True}),
    ("POST", "/api/users/3/invite", None),
    ("PATCH", "/api/users/2", {"is_admin": True}),
    ("DELETE", "/api/users/2", None),
    ("DELETE", "/api/users/2/passkeys/{passkey}", None),
]


@pytest.mark.parametrize("revoked", [True, False], ids=["abgemeldet", "kein-admin-mehr"])
@pytest.mark.parametrize("method, path, body", ADMIN_REQUESTS)
def test_waiting_admin_request_needs_the_right_until_the_end(app, family, method, path, body, revoked):
    """Gestohlenes Handy eines Admins: Nach dem Abmelden legt es kein neues Admin-Konto mehr an."""
    admin, anna = family
    c = app.state.ctx
    assert admin.client.post("/api/users", json={"username": "ben", "display_name": "Ben"}).json()["id"] == 3
    passkey = anna.client.get("/api/passkeys").json()["passkeys"][0]["id"]
    thief = _second_device(app, admin)

    def state():
        with c.db.connect() as conn:
            return [[tuple(r) for r in conn.execute(sql)] for sql in (
                "SELECT id, username, status, id<>1 AND is_admin FROM users", "SELECT * FROM invites", "SELECT id FROM credentials")]
    before = state()

    def change(conn):
        if revoked:
            c.sessions.delete_user(1, keep=admin.client.cookies.get(COOKIE))
        else:
            conn.execute("UPDATE users SET is_admin=0 WHERE id=1")
    r = _while_waiting(c, lambda: thief.request(method, path.format(passkey=passkey), json=body), change)
    assert r.status_code == (401 if revoked else 403), r.text
    assert state() == before
    assert anna.client.get("/api/docs").status_code == 200


def test_other_devices_are_signed_out_before_the_change_is_visible(app, admin, monkeypatch):
    """Sonst käme zwischen Commit und Abmelden noch eine wartende Anfrage der alten Sitzung dran."""
    c = app.state.ctx
    assert admin._register(admin.client.post("/api/passkeys/begin")).status_code == 200
    first, second = [p["id"] for p in admin.client.get("/api/passkeys").json()["passkeys"]]
    real, inside = c.sessions.delete_user, []

    def delete_user(*args, **kwargs):
        with c.db.connect() as conn:
            conn.execute("PRAGMA busy_timeout=0")
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("ROLLBACK")
                inside.append(False)
            except Exception as exc:  # noqa: BLE001
                inside.append("locked" in str(exc))
        real(*args, **kwargs)
    monkeypatch.setattr(c.sessions, "delete_user", delete_user)
    assert admin.client.post("/api/passphrase", json={"passphrase": "neu-und-geheim-1"}).status_code == 200
    assert admin.client.post("/api/recovery-code").status_code == 200
    assert admin.client.delete(f"/api/passkeys/{first}").status_code == 200
    assert admin._register(admin.client.post("/api/passkeys/begin"), "noch-eine-passphrase").status_code == 200
    assert admin.client.delete(f"/api/users/1/passkeys/{second}").status_code == 200
    anna = admin.client.post("/api/users", json={"username": "anna", "display_name": "Anna"}).json()["id"]
    with c.db.transaction() as conn:
        conn.execute("UPDATE users SET status='active' WHERE id=?", (anna,))
    assert admin.client.patch(f"/api/users/{anna}", json={"disabled": True}).status_code == 200
    assert admin.client.delete(f"/api/users/{anna}").status_code == 200
    assert inside == [True] * 7


def test_old_recovery_code_fails_when_renewed_meanwhile(app, admin, monkeypatch):
    real, renewed = keys.unwrap, []

    def unwrap(conn, user_id, kind, *args):
        found = real(conn, user_id, kind, *args)
        if kind == "recovery" and not renewed:  # gleich nach der ersten Prüfung
            renewed.append(admin.client.post("/api/recovery-code").status_code)
        return found
    monkeypatch.setattr(keys, "unwrap", unwrap)
    other = new_client(app)
    r = other.post("/api/recover", json={"username": "rene", "recovery_code": admin.recovery_code})
    assert renewed == [200] and r.status_code == 401
    assert other.get("/api/docs").status_code == 401


@pytest.mark.parametrize("number", ["9" * 30, "²", "-1", ""])
def test_impossible_upload_keys_are_401(app, number):
    r = new_client(app).post("/api/inbox", headers={"Authorization": f"Bearer ss1_{number}_x".encode()})
    assert r.status_code == 401


USER_REQUESTS = [
    ("PATCH", "/api/docs/{own}", {"visibility": "shared"}),
    ("POST", "/api/docs/category", {"ids": ["{own}"], "category_id": 1}),
    ("POST", "/api/docs/counted", {"ids": ["{own}"], "uncounted": True}),
    ("POST", "/api/docs/{own}/ocr", None),
    ("DELETE", "/api/docs/{own}", None),
    ("POST", "/api/docs/{trashed}/restore", None),
    ("DELETE", "/api/docs/{trashed}/purge", None),
    ("POST", "/api/categories", {"name": "Neu"}),
    ("PATCH", "/api/categories/1", {"name": "Neu"}),
    ("DELETE", "/api/categories/1", None),
    ("POST", "/api/doctypes", {"name": "Neu"}),
    ("PATCH", "/api/doctypes/1", {"name": "Neu"}),
    ("DELETE", "/api/doctypes/1", None),
    ("POST", "/api/filters", {"name": "Neu", "params": "q=neu"}),
    ("DELETE", "/api/filters/1", None),
    ("PUT", "/api/home/widgets", {"widgets": []}),
]


@pytest.mark.parametrize("requests", [USER_REQUESTS[::2], USER_REQUESTS[1::2]], ids=["gerade", "ungerade"])  # unter MAX_PARALLEL
@pytest.mark.parametrize("locked", [True, False], ids=["gesperrt", "abgemeldet"])
def test_waiting_changes_of_a_revoked_user_are_dropped(app, family, locked, requests):
    """Auch eine Anfrage, die beim Sperren schon auf die Datenbank wartet, löscht und ändert nichts mehr."""
    admin, anna = family
    c = app.state.ctx
    own, trashed = (anna.upload("private").json()["id"] for _ in range(2))
    c.ocr.wait(100)
    assert anna.client.delete(f"/api/docs/{trashed}").status_code == 200
    assert anna.client.post("/api/filters", json={"name": "Alt", "params": "q=alt"}).status_code == 200

    def state():
        with c.db.connect() as conn:
            return [[tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in (
                "documents", "categories", "doc_types", "saved_filters", "settings", "audit_log")]
    before = state()

    def fill(value):
        if isinstance(value, dict):
            return {k: fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [fill(v) for v in value]
        return value.format(own=own, trashed=trashed) if isinstance(value, str) else value

    answers = {}

    def send(method, path, body):
        client = new_client(app)
        client.cookies = anna.client.cookies
        answers[method, path] = client.request(method, fill(path), json=fill(body)).status_code
    threads = [threading.Thread(target=send, args=r) for r in requests]
    with c.db.transaction() as conn:
        for t in threads:
            t.start()
        time.sleep(1.5)
        assert all(t.is_alive() for t in threads), answers
        if locked:
            conn.execute("UPDATE users SET status='disabled' WHERE id=2")
        else:
            c.sessions.delete_user(2)
    for t in threads:
        t.join(30)
    assert answers == {(m, p): 401 for m, p, _ in requests}
    assert state() == before


def test_waiting_deletion_needs_the_admin_right_until_the_end(app, family):
    admin, anna = family
    c = app.state.ctx
    doc = anna.upload("shared").json()["id"]
    c.ocr.wait(100)
    r = _while_waiting(c, lambda: admin.client.delete(f"/api/docs/{doc}"),
                       lambda conn: conn.execute("UPDATE users SET is_admin=0 WHERE id=1"))
    assert r.status_code == 403
    assert anna.client.get(f"/api/docs/{doc}").status_code == 200


@pytest.mark.parametrize("action", ["crop", "uncrop"])
def test_photo_is_not_changed_after_the_lockout(app, family, monkeypatch, action):
    """Zuschneiden wartet auf einen Platz und rechnet dann: inzwischen kann der Benutzer gesperrt sein."""
    admin, anna = family
    c = app.state.ctx
    doc = anna.upload("shared").json()["id"]
    c.ocr.wait(100)
    monkeypatch.setattr(storage, "straighten_page", lambda data, stored=True: (data + b" ", b"thumb"))
    if action == "uncrop":
        assert anna.client.post(f"/api/docs/{doc}/pages/1/crop").json() == {"changed": True}
    page = admin.client.get(f"/api/docs/{doc}/pages/1").content
    real = c.ocr._replace

    def replace(*args, **kwargs):
        assert admin.client.patch("/api/users/2", json={"disabled": True}).status_code == 200
        return real(*args, **kwargs)
    monkeypatch.setattr(c.ocr, "_replace", replace)
    assert anna.client.post(f"/api/docs/{doc}/pages/1/{action}").status_code == 401
    assert admin.client.get(f"/api/docs/{doc}/pages/1").content == page
