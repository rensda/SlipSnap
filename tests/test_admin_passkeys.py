"""Admin entfernt Passkeys anderer Benutzer, ohne Zugriff auf deren private Dokumente zu bekommen."""
from conftest import new_client


def _pks(client, uid):
    r = client.get(f"/api/users/{uid}/passkeys")
    assert r.status_code == 200, r.text
    return r.json()


def _uid(admin, username):
    return next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == username)


def test_admin_revokes_other_users_passkey(app, family):
    admin, anna = family
    secret = anna.upload("private").json()
    aid = _uid(admin, "anna")
    data = _pks(admin.client, aid)
    assert len(data["passkeys"]) == 1 and data["has_recovery"] is True
    # Admin sieht nur Metadaten, keine Schlüssel
    assert set(data["passkeys"][0]) == {"id", "name", "created_at", "last_used_at"}

    # Nicht-Admins dürfen das nicht
    assert anna.client.get(f"/api/users/{_uid(admin, 'rene')}/passkeys").status_code == 403
    assert anna.client.delete(f"/api/users/{aid}/passkeys/{data['passkeys'][0]['id']}").status_code == 403

    # Auch den letzten Passkey eines anderen Benutzers entfernen
    r = admin.client.delete(f"/api/users/{aid}/passkeys/{data['passkeys'][0]['id']}")
    assert r.status_code == 200 and r.json() == {"ok": True, "remaining": 0}
    assert _pks(admin.client, aid)["passkeys"] == []
    assert admin.client.delete(f"/api/users/{aid}/passkeys/{data['passkeys'][0]['id']}").status_code == 404

    # Anna ist überall abgemeldet und kommt mit dem Passkey nicht mehr hinein
    assert anna.client.get("/api/docs").status_code == 401
    assert anna.login().status_code != 200

    # Der Admin bekommt dadurch keinen Zugriff auf Annas privates Dokument
    assert admin.client.get(f"/api/docs/{secret['id']}").status_code in (403, 404)

    # Mit dem Wiederherstellungsschlüssel ist Anna wieder drin, privates Dokument lesbar
    other = new_client(app)
    r = other.post("/api/recover", json={"username": "anna", "recovery_code": anna.recovery_code})
    assert r.status_code == 200, r.text
    assert other.get(f"/api/docs/{secret['id']}").status_code == 200


def test_admin_cannot_remove_own_last_passkey(admin):
    me = _uid(admin, "rene")
    pk = _pks(admin.client, me)["passkeys"][0]["id"]
    assert admin.client.delete(f"/api/users/{me}/passkeys/{pk}").status_code == 400
    assert admin.client.delete(f"/api/users/{me}/passkeys/!!kaputt").status_code == 404
    assert admin.client.get("/api/users/9999/passkeys").status_code == 404


def test_promote_and_demote_admin(family):
    admin, anna = family
    aid, me = _uid(admin, "anna"), _uid(admin, "rene")
    assert anna.client.get("/api/users").status_code == 403
    assert admin.client.patch(f"/api/users/{aid}", json={"is_admin": True}).status_code == 200
    assert anna.client.get("/api/users").status_code == 200  # wirkt sofort, ohne neu anmelden
    # Jetzt kann Anna Rene zurückstufen, aber nicht den letzten Admin entfernen
    assert anna.client.patch(f"/api/users/{me}", json={"is_admin": False}).status_code == 200
    assert anna.client.patch(f"/api/users/{aid}", json={"is_admin": False}).status_code == 400
    assert admin.client.get("/api/users").status_code == 403

